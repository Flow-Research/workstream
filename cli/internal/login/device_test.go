package login

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"golang.org/x/oauth2"
)

type deviceFixture struct {
	*fixture
	deviceStatus     int
	deviceBody       map[string]any
	pollResponses    []func(w http.ResponseWriter)
	pollIndex        int
	deviceCalls      int
	lastDeviceScope  string
	lastDeviceClient string
	lastChallenge    string
	lastMethod       string
	lastVerifier     string
	slept            []time.Duration
}

func newDeviceFixture(t *testing.T) *deviceFixture {
	t.Helper()
	base := newFixture(t)
	df := &deviceFixture{
		fixture:      base,
		deviceStatus: http.StatusOK,
	}
	base.server.Close()
	base.server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/realms/flow/.well-known/openid-configuration":
			metadata := map[string]any{
				"issuer":                                base.issuer,
				"authorization_endpoint":                base.issuer + "/protocol/openid-connect/auth",
				"token_endpoint":                        base.issuer + "/protocol/openid-connect/token",
				"device_authorization_endpoint":         base.issuer + "/protocol/openid-connect/auth/device",
				"jwks_uri":                              base.issuer + "/protocol/openid-connect/certs",
				"id_token_signing_alg_values_supported": []string{"RS256"},
				"code_challenge_methods_supported":      []string{"S256"},
			}
			for k, v := range base.metadata {
				metadata[k] = v
			}
			json.NewEncoder(w).Encode(metadata)
		case "/realms/flow/protocol/openid-connect/certs":
			enc := func(b []byte) string { return encodeBase64URL(b) }
			entry := map[string]any{
				"kty": "RSA", "kid": "test", "alg": "RS256", "use": base.keyUse,
				"n": enc(base.key.N.Bytes()), "e": enc([]byte{1, 0, 1}),
			}
			json.NewEncoder(w).Encode(map[string]any{"keys": []any{entry}})
		case "/realms/flow/protocol/openid-connect/auth/device":
			df.deviceCalls++
			r.ParseForm()
			df.lastDeviceClient = r.Form.Get("client_id")
			df.lastDeviceScope = r.Form.Get("scope")
			df.lastChallenge = r.Form.Get("code_challenge")
			df.lastMethod = r.Form.Get("code_challenge_method")
			w.WriteHeader(df.deviceStatus)
			body := map[string]any{
				"device_code":               "secret-device-code-123",
				"user_code":                 "ABCD-EFGH",
				"verification_uri":          base.issuer + "/device",
				"verification_uri_complete": base.issuer + "/device?user_code=ABCD-EFGH",
				"expires_in":                600,
				"interval":                  5,
			}
			for k, v := range df.deviceBody {
				body[k] = v
			}
			json.NewEncoder(w).Encode(body)
		case "/realms/flow/protocol/openid-connect/token":
			base.tokenCalls++
			r.ParseForm()
			if r.Form.Get("grant_type") == "refresh_token" {
				base.refreshes++
				json.NewEncoder(w).Encode(map[string]any{
					"access_token":  base.signed(nil),
					"refresh_token": "rotated-refresh",
					"token_type":    "Bearer",
					"expires_in":    300,
				})
				return
			}
			if r.Form.Get("grant_type") != deviceGrantType || r.Form.Get("client_id") != ClientID {
				w.WriteHeader(http.StatusBadRequest)
				io.WriteString(w, `{"error":"invalid_request"}`)
				return
			}
			df.lastVerifier = r.Form.Get("code_verifier")
			if df.lastMethod != "S256" || df.lastChallenge == "" || oauth2.S256ChallengeFromVerifier(df.lastVerifier) != df.lastChallenge {
				w.WriteHeader(http.StatusBadRequest)
				io.WriteString(w, `{"error":"invalid_grant"}`)
				return
			}
			if df.pollIndex < len(df.pollResponses) {
				fn := df.pollResponses[df.pollIndex]
				df.pollIndex++
				fn(w)
				return
			}
			json.NewEncoder(w).Encode(map[string]any{
				"access_token":  base.signed(nil),
				"refresh_token": "device-refresh",
				"token_type":    "Bearer",
				"expires_in":    300,
			})
		case "/realms/flow/protocol/openid-connect/revoke":
			r.ParseForm()
			if r.Form.Get("client_id") != ClientID || r.Form.Get("token_type_hint") != "refresh_token" || r.Form.Get("token") == "" {
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			w.WriteHeader(http.StatusOK)
		default:
			http.NotFound(w, r)
		}
	}))
	base.issuer = base.server.URL + "/realms/flow"
	h := base.server.Client()
	h.Timeout = 5 * time.Second
	h.Transport = boundedTransport{h.Transport}
	h.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	base.client = &Client{
		HTTP: h,
		sleep: func(_ context.Context, d time.Duration) error {
			df.slept = append(df.slept, d)
			return nil
		},
	}
	t.Cleanup(base.server.Close)
	return df
}

func encodeBase64URL(b []byte) string {
	return strings.TrimRight(strings.ReplaceAll(strings.ReplaceAll(
		func() string {
			var buf bytes.Buffer
			enc := json.NewEncoder(&buf)
			_ = enc.Encode(b)
			return strings.Trim(strings.TrimSpace(buf.String()), `"`)
		}(), "+", "-"), "/", "_"), "=")
}

func TestLoginDeviceWithBackoffAndStoreLifecycle(t *testing.T) {
	df := newDeviceFixture(t)
	df.pollResponses = []func(w http.ResponseWriter){
		func(w http.ResponseWriter) {
			w.WriteHeader(http.StatusBadRequest)
			io.WriteString(w, `{"error":"authorization_pending"}`)
		},
		func(w http.ResponseWriter) {
			w.WriteHeader(http.StatusBadRequest)
			io.WriteString(w, `{"error":"slow_down"}`)
		},
		func(w http.ResponseWriter) {
			json.NewEncoder(w).Encode(map[string]any{
				"access_token":  df.signed(nil),
				"refresh_token": "device-refresh",
				"token_type":    "Bearer",
				"expires_in":    300,
			})
		},
	}
	mode := StoreModeFile
	if runtime.GOOS == "windows" {
		mode = StoreModeKeychain
	}
	store := Store{Directory: filepath.Join(t.TempDir(), "workstream"), Mode: mode}
	var out bytes.Buffer
	if err := df.client.LoginDevice(context.Background(), store, df.issuer, DefaultAPI, &out); err != nil {
		t.Fatalf("device login failed: %v", err)
	}
	if df.lastDeviceClient != ClientID || df.lastDeviceScope != "openid workstream:access workstream-api-audience offline_access" {
		t.Fatalf("unexpected device request client=%q scope=%q", df.lastDeviceClient, df.lastDeviceScope)
	}
	if len(df.slept) != 3 || df.slept[0] != 5*time.Second || df.slept[1] != 5*time.Second || df.slept[2] != 10*time.Second {
		t.Fatalf("expected slow_down backoff [5s 5s 10s], got %v", df.slept)
	}
	printed := out.String()
	if !strings.Contains(printed, df.issuer+"/device") || !strings.Contains(printed, "ABCD-EFGH") {
		t.Fatalf("missing verification prompt: %s", printed)
	}
	if strings.Contains(printed, "secret-device-code-123") || strings.Contains(printed, df.lastVerifier) {
		t.Fatal("device_code or code_verifier leaked to output")
	}

	if runtime.GOOS != "windows" {
		info, err := os.Lstat(store.filePath())
		if err != nil {
			t.Fatalf("expected session file: %v", err)
		}
		if info.Mode().Perm() != 0600 {
			t.Fatalf("expected 0600 file perms, got %o", info.Mode().Perm())
		}
	}
	bound, token, err := df.client.Credential(context.Background(), store, DefaultAPI)
	if err != nil || bound != DefaultAPI || token == "" {
		t.Fatalf("credential read failed: bound=%q err=%v", bound, err)
	}
	if err := df.client.Logout(context.Background(), store); err != nil {
		t.Fatalf("logout failed: %v", err)
	}
	if runtime.GOOS != "windows" {
		if _, err := os.Lstat(store.filePath()); !os.IsNotExist(err) {
			t.Fatalf("session file was not removed on logout: %v", err)
		}
	}
}

func TestLoginDeviceRejectsUntrustedEndpointAndVerificationURI(t *testing.T) {
	t.Run("missing device endpoint", func(t *testing.T) {
		df := newDeviceFixture(t)
		df.metadata = map[string]any{"device_authorization_endpoint": "https://evil.example/device"}
		store := Store{Directory: filepath.Join(t.TempDir(), "workstream"), Mode: StoreModeKeychain}
		var out bytes.Buffer
		err := df.client.LoginDevice(context.Background(), store, df.issuer, DefaultAPI, &out)
		if err == nil || !strings.Contains(err.Error(), "device authorization endpoint") {
			t.Fatalf("expected endpoint rejection, got %v", err)
		}
		if df.deviceCalls != 0 {
			t.Fatal("contacted untrusted device endpoint")
		}
	})

	t.Run("foreign verification_uri", func(t *testing.T) {
		for _, badURI := range []string{
			"https://phish.example/realms/flow/device",
			"https://127.0.0.1/realms/flow/../../evil",
			"https://127.0.0.1/realms/flow/protocol/openid-connect/logout",
			"https://127.0.0.1/realms/flow/device?x=1 2",
			"https://127.0.0.1/realms/flow/device\u202e",
			"https://127.0.0.1/realms/flow/device\u009b",
		} {
			df := newDeviceFixture(t)
			uri := strings.Replace(badURI, "https://127.0.0.1", df.server.URL, 1)
			df.deviceBody = map[string]any{"verification_uri": uri}
			store := Store{Directory: filepath.Join(t.TempDir(), "workstream"), Mode: StoreModeKeychain}
			var out bytes.Buffer
			err := df.client.LoginDevice(context.Background(), store, df.issuer, DefaultAPI, &out)
			if err == nil || !strings.Contains(err.Error(), "invalid device authorization response") {
				t.Fatalf("uri %q: expected verification_uri rejection, got %v", uri, err)
			}
		}
	})

	t.Run("foreign verification_uri_complete suppressed", func(t *testing.T) {
		df := newDeviceFixture(t)
		df.deviceBody = map[string]any{"verification_uri_complete": "https://phish.example/realms/flow/device?user_code=ABCD"}
		store := Store{Directory: filepath.Join(t.TempDir(), "workstream"), Mode: StoreModeKeychain}
		var out bytes.Buffer
		if err := df.client.LoginDevice(context.Background(), store, df.issuer, DefaultAPI, &out); err != nil {
			t.Fatalf("expected valid primary URI to succeed, got %v", err)
		}
		if strings.Contains(out.String(), "phish.example") {
			t.Fatal("printed untrusted verification_uri_complete")
		}
	})

	t.Run("declined and expired", func(t *testing.T) {
		for _, tc := range []struct {
			code string
			want string
		}{
			{"access_denied", "declined"},
			{"expired_token", "timed out"},
		} {
			df := newDeviceFixture(t)
			df.pollResponses = []func(w http.ResponseWriter){
				func(w http.ResponseWriter) {
					w.WriteHeader(http.StatusBadRequest)
					json.NewEncoder(w).Encode(map[string]string{"error": tc.code})
				},
			}
			store := Store{Directory: filepath.Join(t.TempDir(), "workstream"), Mode: StoreModeKeychain}
			var out bytes.Buffer
			err := df.client.LoginDevice(context.Background(), store, df.issuer, DefaultAPI, &out)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("case %s: expected %q, got %v", tc.code, tc.want, err)
			}
		}
	})
}

func TestFileStoreGuardsAndInvalidStoreMode(t *testing.T) {
	if _, err := StoreForMode("plaintext"); err == nil {
		t.Fatal("accepted unknown credential store mode")
	}
	if runtime.GOOS == "windows" {
		if _, err := StoreForMode(StoreModeFile); err == nil || !strings.Contains(err.Error(), "not supported on Windows") {
			t.Fatalf("expected Windows file-store rejection, got %v", err)
		}
		return
	}
	dir := filepath.Join(t.TempDir(), "workstream")
	if err := os.MkdirAll(dir, 0700); err != nil {
		t.Fatal(err)
	}
	store := Store{Directory: dir, Mode: StoreModeFile}

	// Reject world-readable session file.
	if err := os.WriteFile(store.filePath(), []byte("abc"), 0644); err != nil {
		t.Fatal(err)
	}
	if _, err := store.read(); err == nil || !strings.Contains(err.Error(), "private regular file") {
		t.Fatalf("expected permission rejection, got %v", err)
	}
	if err := os.Remove(store.filePath()); err != nil {
		t.Fatal(err)
	}

	// Reject symlink at session.dat.
	target := filepath.Join(t.TempDir(), "outside")
	if err := os.WriteFile(target, []byte("abc"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(target, store.filePath()); err != nil {
		t.Fatal(err)
	}
	if err := store.checkAvailable(); err == nil || !strings.Contains(err.Error(), "private regular file") {
		t.Fatalf("expected symlink rejection, got %v", err)
	}
}
