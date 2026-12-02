// Package login owns participant OAuth credentials for the standalone CLI.
package login

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"

	"github.com/gofrs/flock"
	"github.com/zalando/go-keyring"
	"golang.org/x/oauth2"
)

const secretService = "workstream-cli"
const secretAccount = "participant"

const (
	// StoreModeKeychain persists credentials in the OS keychain (default).
	StoreModeKeychain = "keychain"
	// StoreModeFile persists credentials in an opt-in 0600 file for headless environments.
	StoreModeFile = "file"
)

// Session binds one credential to its issuing identity and destination API.
type Session struct {
	Issuer           string        `json:"issuer"`
	APIOrigin        string        `json:"api_origin"`
	Subject          string        `json:"subject"`
	Token            *oauth2.Token `json:"token"`
	RefreshUncertain bool          `json:"refresh_uncertain"`
}

// Store uses the OS credential store by default, or an explicit opt-in 0600 file when Mode is StoreModeFile.
type Store struct {
	Directory string
	Mode      string
}

func DefaultStore() (Store, error) {
	return StoreForMode(StoreModeKeychain)
}

func StoreForMode(mode string) (Store, error) {
	normalized := strings.ToLower(strings.TrimSpace(mode))
	if normalized == "" {
		normalized = StoreModeKeychain
	}
	if normalized != StoreModeKeychain && normalized != StoreModeFile {
		return Store{}, errors.New("credential store must be keychain or file")
	}
	if normalized == StoreModeFile && !fileStoreSupported {
		return Store{}, errors.New("file credential store is not supported on Windows; use the default Windows Credential Manager")
	}
	root, err := os.UserConfigDir()
	if err != nil {
		return Store{}, errors.New("cannot locate the user configuration directory")
	}
	return Store{Directory: filepath.Join(root, "workstream"), Mode: normalized}, nil
}

func (s Store) isFileMode() (bool, error) {
	switch s.Mode {
	case "", StoreModeKeychain:
		return false, nil
	case StoreModeFile:
		if !fileStoreSupported {
			return false, errors.New("file credential store is not supported on Windows; use the default Windows Credential Manager")
		}
		return true, nil
	default:
		return false, errors.New("credential store must be keychain or file")
	}
}

func (s Store) filePath() string {
	return filepath.Join(s.Directory, "session.dat")
}

func (s Store) checkAvailable() error {
	fileMode, err := s.isFileMode()
	if err != nil {
		return err
	}
	if fileMode {
		info, err := os.Lstat(s.filePath())
		if err != nil {
			if os.IsNotExist(err) {
				return nil
			}
			return errors.New("cannot inspect saved login file")
		}
		if !info.Mode().IsRegular() || !ownedPrivate(info, true) {
			return errors.New("saved login file must be a private regular file owned by you")
		}
		return nil
	}
	if _, err := keyring.Get(secretService, secretAccount); err != nil && !errors.Is(err, keyring.ErrNotFound) {
		return errors.New("cannot access the OS credential store; unlock your desktop keychain or opt in to --store file for headless environments")
	}
	return nil
}

func (s Store) locked(action func() error) error {
	if _, err := s.isFileMode(); err != nil {
		return err
	}
	if err := os.MkdirAll(s.Directory, 0700); err != nil {
		return errors.New("cannot create private login directory")
	}
	info, err := os.Lstat(s.Directory)
	if err != nil || !info.IsDir() || info.Mode()&os.ModeSymlink != 0 || !ownedPrivate(info, false) {
		return errors.New("login directory must be private and not a symlink")
	}
	path := filepath.Join(s.Directory, "session.lock")
	if info, err := os.Lstat(path); err == nil {
		if !info.Mode().IsRegular() || !ownedPrivate(info, true) {
			return errors.New("unsafe login lock file")
		}
	} else if !os.IsNotExist(err) {
		return errors.New("cannot inspect login lock")
	}
	lock := flock.New(path, flock.SetPermissions(0600))
	ok, err := lock.TryLock()
	if err != nil || !ok {
		return errors.New("another login operation is running; retry after it finishes")
	}
	defer lock.Close()
	return action()
}

func (s Store) read() (*Session, error) {
	fileMode, err := s.isFileMode()
	if err != nil {
		return nil, err
	}
	if fileMode {
		return s.readFile()
	}
	raw, err := keyring.Get(secretService, secretAccount)
	if errors.Is(err, keyring.ErrNotFound) {
		return nil, errors.New("not signed in; run workstream login")
	}
	if err != nil {
		return nil, errors.New("cannot access the OS credential store; unlock your desktop keychain or opt in to WORKSTREAM_CREDENTIAL_STORE=file for headless environments")
	}
	return decodeSession(raw)
}

func (s Store) readFile() (*Session, error) {
	path := s.filePath()
	info, err := os.Lstat(path)
	if err != nil {
		if os.IsNotExist(err) {
			return nil, errors.New("not signed in; run workstream login --device --store file")
		}
		return nil, errors.New("cannot inspect saved login file")
	}
	if !info.Mode().IsRegular() || !ownedPrivate(info, true) {
		return nil, errors.New("saved login file must be a private regular file owned by you")
	}
	if info.Size() > 65536 {
		return nil, errors.New("invalid saved session; run workstream login")
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, errors.New("cannot read saved login file")
	}
	defer file.Close()
	openedInfo, err := file.Stat()
	if err != nil || !os.SameFile(info, openedInfo) || !openedInfo.Mode().IsRegular() || !ownedPrivate(openedInfo, true) {
		return nil, errors.New("saved login file changed unsafely during read")
	}
	raw, err := io.ReadAll(io.LimitReader(file, 65537))
	if err != nil || len(raw) > 65536 {
		return nil, errors.New("invalid saved session; run workstream login")
	}
	return decodeSession(strings.TrimSpace(string(raw)))
}

func decodeSession(raw string) (*Session, error) {
	invalid := errors.New("invalid saved session; run workstream login")
	if len(raw) > 65536 {
		return nil, invalid
	}
	packed, err := base64.RawStdEncoding.DecodeString(raw)
	if err != nil {
		return nil, invalid
	}
	reader, err := zlib.NewReader(bytes.NewReader(packed))
	if err != nil {
		return nil, invalid
	}
	defer reader.Close()
	data, err := io.ReadAll(io.LimitReader(reader, 65537))
	if err != nil || len(data) > 65536 {
		return nil, invalid
	}
	var result Session
	if json.Unmarshal(data, &result) != nil || result.Token == nil {
		return nil, invalid
	}
	return &result, nil
}

func encodeSession(session *Session) (string, error) {
	data, err := json.Marshal(session)
	if err != nil || len(data) > 65536 {
		return "", errors.New("cannot encode login session")
	}
	var packed bytes.Buffer
	writer := zlib.NewWriter(&packed)
	if _, err = writer.Write(data); err != nil {
		return "", errors.New("cannot encode login session")
	}
	if err = writer.Close(); err != nil {
		return "", errors.New("cannot encode login session")
	}
	encoded := base64.RawStdEncoding.EncodeToString(packed.Bytes())
	if len(encoded) > 65536 {
		return "", errors.New("cannot encode login session")
	}
	return encoded, nil
}

func (s Store) save(session *Session) error {
	fileMode, err := s.isFileMode()
	if err != nil {
		return err
	}
	data, err := encodeSession(session)
	if err != nil {
		return err
	}
	if fileMode {
		return s.saveFile(data)
	}
	if err = keyring.Set(secretService, secretAccount, data); err != nil {
		if errors.Is(err, keyring.ErrSetDataTooBig) {
			return errors.New("login session exceeds this OS credential store's capacity; contact the identity administrator to reduce token claims")
		}
		return errors.New("cannot save session in the OS credential store; unlock your desktop keychain")
	}
	return nil
}

func (s Store) saveFile(data string) error {
	path := s.filePath()
	if info, err := os.Lstat(path); err == nil {
		if !info.Mode().IsRegular() || !ownedPrivate(info, true) {
			return errors.New("saved login file must be a private regular file owned by you")
		}
	} else if !os.IsNotExist(err) {
		return errors.New("cannot inspect saved login file")
	}
	tmpPath := filepath.Join(s.Directory, ".session."+randomValue()+".tmp")
	file, err := os.OpenFile(tmpPath, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return errors.New("cannot create private login file")
	}
	cleanup := func() { _ = os.Remove(tmpPath) }
	if _, err = io.WriteString(file, data); err != nil {
		_ = file.Close()
		cleanup()
		return errors.New("cannot write private login file")
	}
	if err = file.Sync(); err != nil {
		_ = file.Close()
		cleanup()
		return errors.New("cannot flush private login file")
	}
	if err = file.Close(); err != nil {
		cleanup()
		return errors.New("cannot close private login file")
	}
	if err = os.Rename(tmpPath, path); err != nil {
		cleanup()
		return errors.New("cannot replace saved login file")
	}
	dir, err := os.Open(s.Directory)
	if err != nil {
		return errors.New("cannot open login directory for sync")
	}
	syncErr := dir.Sync()
	closeErr := dir.Close()
	if syncErr != nil || closeErr != nil {
		return errors.New("cannot synchronize login directory")
	}
	return nil
}

func (s Store) remove() error {
	fileMode, err := s.isFileMode()
	if err != nil {
		return err
	}
	if fileMode {
		err = os.Remove(s.filePath())
		if err != nil && !os.IsNotExist(err) {
			return errors.New("cannot remove saved login file")
		}
		return nil
	}
	err = keyring.Delete(secretService, secretAccount)
	if err != nil && !errors.Is(err, keyring.ErrNotFound) {
		return errors.New("cannot remove session from the OS credential store")
	}
	return nil
}
