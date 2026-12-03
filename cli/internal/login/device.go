package login

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
	"unicode"

	"golang.org/x/oauth2"
)

const deviceGrantType = "urn:ietf:params:oauth:grant-type:device_code"

type deviceAuthResponse struct {
	DeviceCode              string `json:"device_code"`
	UserCode                string `json:"user_code"`
	VerificationURI         string `json:"verification_uri"`
	VerificationURIComplete string `json:"verification_uri_complete"`
	ExpiresIn               int    `json:"expires_in"`
	Interval                int    `json:"interval"`
}

func hasControlChar(value string) bool {
	return strings.ContainsFunc(value, func(r rune) bool {
		return !unicode.IsPrint(r) || unicode.Is(unicode.Cf, r)
	})
}

func validVerificationURI(raw, issuerURL string) bool {
	if raw == "" || len(raw) > 2048 || hasControlChar(raw) || strings.ContainsFunc(raw, unicode.IsSpace) {
		return false
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.Host == "" || u.User != nil || u.Fragment != "" {
		return false
	}
	iss, err := url.Parse(issuerURL)
	if err != nil || u.Host != iss.Host {
		return false
	}
	if u.Path == "" || strings.Contains(u.Path, "..") || strings.Contains(u.Path, "//") {
		return false
	}
	return u.Path == "/device" || strings.HasSuffix(u.Path, "/device")
}

func (c *Client) waitPoll(ctx context.Context, d time.Duration) error {
	if c.sleep != nil {
		return c.sleep(ctx, d)
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return errors.New("login cancelled")
	case <-timer.C:
		return nil
	}
}

// LoginDevice performs OAuth 2.0 Device Authorization Grant (RFC 8628) login for headless environments.
func (c *Client) LoginDevice(ctx context.Context, store Store, issuerURL, apiURL string, output io.Writer) error {
	apiOrigin, err := origin(apiURL)
	if err != nil {
		return err
	}
	return store.locked(func() error {
		if err := store.checkAvailable(); err != nil {
			return err
		}
		p, config, err := c.provider(ctx, issuerURL)
		if err != nil {
			return err
		}
		var metadata struct {
			DeviceEndpoint string `json:"device_authorization_endpoint"`
		}
		if p.Claims(&metadata) != nil || !sameOriginHTTPS(issuerURL, metadata.DeviceEndpoint) {
			return errors.New("identity provider does not advertise the trusted device authorization endpoint")
		}

		verifier := oauth2.GenerateVerifier()
		form := url.Values{
			"client_id":             {ClientID},
			"scope":                 {strings.Join(scopes, " ")},
			"code_challenge":        {oauth2.S256ChallengeFromVerifier(verifier)},
			"code_challenge_method": {"S256"},
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, metadata.DeviceEndpoint, strings.NewReader(form.Encode()))
		if err != nil {
			return errors.New("cannot build device authorization request")
		}
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		res, err := c.HTTP.Do(req)
		if err != nil {
			return errors.New("cannot contact identity device authorization endpoint")
		}
		var deviceResp deviceAuthResponse
		decodeErr := json.NewDecoder(res.Body).Decode(&deviceResp)
		res.Body.Close()
		if res.StatusCode != http.StatusOK || decodeErr != nil {
			return errors.New("identity rejected device authorization request")
		}
		if deviceResp.DeviceCode == "" || len(deviceResp.DeviceCode) > 4096 || hasControlChar(deviceResp.DeviceCode) ||
			deviceResp.UserCode == "" || len(deviceResp.UserCode) > 128 || hasControlChar(deviceResp.UserCode) ||
			!validVerificationURI(deviceResp.VerificationURI, issuerURL) ||
			deviceResp.ExpiresIn < 30 || deviceResp.ExpiresIn > 1800 {
			return errors.New("identity returned an invalid device authorization response")
		}

		fmt.Fprintln(output, "To sign in, open this URL in a browser:", deviceResp.VerificationURI)
		fmt.Fprintln(output, "Enter code:", deviceResp.UserCode)
		if validVerificationURI(deviceResp.VerificationURIComplete, issuerURL) {
			fmt.Fprintln(output, "Or open directly:", deviceResp.VerificationURIComplete)
		}
		fmt.Fprintln(output, "Waiting for approval...")

		interval := time.Duration(deviceResp.Interval) * time.Second
		if interval <= 0 {
			interval = 5 * time.Second
		}
		maxWait := time.Duration(deviceResp.ExpiresIn) * time.Second
		if maxWait > 10*time.Minute {
			maxWait = 10 * time.Minute
		}
		deadline := time.Now().Add(maxWait)

		for {
			if time.Now().Add(interval).After(deadline) {
				return errors.New("login timed out; run workstream login --device again")
			}
			if err := c.waitPoll(ctx, interval); err != nil {
				return err
			}
			token, status, pollErr := c.pollDeviceToken(ctx, config.Endpoint.TokenURL, deviceResp.DeviceCode, verifier)
			if pollErr != nil {
				return pollErr
			}
			switch status {
			case "pending":
				continue
			case "slow_down":
				interval += 5 * time.Second
				continue
			case "approved":
				subject, err := c.verify(ctx, p, token, "")
				if err != nil {
					return err
				}
				if err = store.save(&Session{Issuer: issuerURL, APIOrigin: apiOrigin, Subject: subject, Token: token}); err != nil {
					return err
				}
				fmt.Fprintln(output, "Signed in. You can now run workstream whoami.")
				return nil
			}
		}
	})
}

func (c *Client) pollDeviceToken(ctx context.Context, tokenURL, deviceCode, verifier string) (*oauth2.Token, string, error) {
	form := url.Values{
		"grant_type":    {deviceGrantType},
		"client_id":     {ClientID},
		"device_code":   {deviceCode},
		"code_verifier": {verifier},
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, tokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return nil, "", errors.New("cannot build device token request")
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	res, err := c.HTTP.Do(req)
	if err != nil {
		return nil, "", errors.New("cannot contact identity token endpoint")
	}
	defer res.Body.Close()

	if res.StatusCode == http.StatusOK {
		var payload struct {
			AccessToken  string `json:"access_token"`
			RefreshToken string `json:"refresh_token"`
			TokenType    string `json:"token_type"`
			ExpiresIn    int    `json:"expires_in"`
		}
		if json.NewDecoder(res.Body).Decode(&payload) != nil {
			return nil, "", errors.New("identity returned an invalid token response")
		}
		token := &oauth2.Token{
			AccessToken:  payload.AccessToken,
			RefreshToken: payload.RefreshToken,
			TokenType:    payload.TokenType,
		}
		if payload.ExpiresIn > 0 {
			token.Expiry = time.Now().Add(time.Duration(payload.ExpiresIn) * time.Second)
		}
		return token, "approved", nil
	}

	if res.StatusCode == http.StatusBadRequest {
		var errBody struct {
			Error string `json:"error"`
		}
		if json.NewDecoder(res.Body).Decode(&errBody) != nil {
			return nil, "", errors.New("identity rejected device token poll")
		}
		switch errBody.Error {
		case "authorization_pending":
			return nil, "pending", nil
		case "slow_down":
			return nil, "slow_down", nil
		case "access_denied":
			return nil, "", errors.New("sign-in was declined; no credential was saved")
		case "expired_token":
			return nil, "", errors.New("login timed out; run workstream login --device again")
		default:
			return nil, "", errors.New("identity rejected device authorization; run workstream login --device again")
		}
	}

	return nil, "", errors.New("identity rejected device token poll")
}
