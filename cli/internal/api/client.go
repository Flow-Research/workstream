package api

import (
	"bytes"
	"context"
	"encoding/hex"
	"encoding/json"
	"encoding/json/jsontext"
	jsonv2 "encoding/json/v2"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const maxResponseBytes = 64 * 1024
const maxUpdateBytes = 8 * 1024

var bearerValue = regexp.MustCompile(`^[A-Za-z0-9\-._~+/]+=*$`)
var safeCode = regexp.MustCompile(`^[A-Za-z][A-Za-z0-9_]{0,99}$`)
var safeCorrelation = regexp.MustCompile(`^[0-9a-fA-F-]{36}$`)

// Violation identifies one bounded schema or business-rule error on an input field.
type Violation struct {
	Path    []any  `json:"path"`
	Code    string `json:"code"`
	Message string `json:"message"`
}

// Failure contains bounded public error metadata. Details is populated only
// from validated projections, never an arbitrary error envelope or transport
// exception. Credential reflections are rejected.
type Failure struct {
	Code                string          `json:"code"`
	Message             string          `json:"message,omitempty"`
	Status              int             `json:"status,omitempty"`
	CorrelationID       string          `json:"correlation_id,omitempty"`
	Retryable           bool            `json:"retryable,omitempty"`
	RetryAfter          string          `json:"retry_after,omitempty"`
	Violations          []Violation     `json:"violations,omitempty"`
	ViolationsTruncated bool            `json:"violations_truncated,omitempty"`
	OutcomeUnknown      bool            `json:"outcome_unknown,omitempty"`
	RecoveryHint        string          `json:"-"`
	Details             json.RawMessage `json:"details,omitempty"`
}

func (f *Failure) Error() string {
	if f.OutcomeUnknown {
		known := *f
		known.OutcomeUnknown = false
		hint := f.RecoveryHint
		if hint == "" {
			hint = "update outcome unknown; read whoami before retrying"
		}
		return known.Error() + "; " + hint
	}
	if f.CorrelationID != "" {
		return fmt.Sprintf("%s (HTTP %d; correlation %s)", f.Code, f.Status, f.CorrelationID)
	}
	if f.Status != 0 {
		return fmt.Sprintf("%s (HTTP %d)", f.Code, f.Status)
	}
	return f.Code
}

type Client struct {
	origin         string
	token          string
	http           *http.Client
	guideHTTP      *http.Client
	submissionHTTP *http.Client
	taskBatchHTTP  *http.Client
}

type Profile struct {
	ActorProfileID string   `json:"actor_profile_id"`
	ActorKind      string   `json:"actor_kind"`
	Status         string   `json:"status"`
	Domains        []string `json:"domains"`
	AdminRoles     []string `json:"admin_roles"`
	DisplayName    *string  `json:"display_name"`
	ContactEmail   *string  `json:"contact_email"`
	CreatedAt      string   `json:"created_at"`
	UpdatedAt      string   `json:"updated_at"`
	LastSeenAt     *string  `json:"last_seen_at"`
}

type AuthorizationContext struct {
	ActorProfileID     string   `json:"actor_profile_id"`
	Status             string   `json:"status"`
	ProjectID          string   `json:"project_id"`
	AdminRoles         []string `json:"admin_roles"`
	ProjectRoles       []string `json:"project_roles"`
	EffectiveActionIDs []string `json:"effective_action_ids"`
}

type Result[T any] struct {
	Raw   json.RawMessage
	Value T
}

// ProfileUpdate distinguishes absent fields from explicit clearing. Validation
// of text and authority remains with the public Workstream API.
type ProfileUpdate struct {
	DisplayName      *string
	ClearDisplayName bool
}

func New(origin, token string) (*Client, error) {
	normalized, err := validateOrigin(origin)
	if err != nil {
		return nil, err
	}
	if len(token) == 0 || len(token) > 8192 || !bearerValue.MatchString(token) {
		return nil, errors.New("WORKSTREAM_TOKEN must contain one unprefixed bearer value")
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	client := &http.Client{
		Transport: transport,
		Timeout:   12 * time.Second,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	// Binary guide transfers include server-side whole-original verification
	// up to 512 MiB. Keep them bounded without applying the JSON deadline.
	guideTransport := transport.Clone()
	guideTransport.ResponseHeaderTimeout = 2 * time.Minute
	guideHTTP := *client
	guideHTTP.Transport = guideTransport
	guideHTTP.Timeout = 10 * time.Minute
	// Submissions have independent five-minute upload and PRE envelopes.
	// Keep a response margin after both and leave guide transfers unchanged.
	submissionTransport := transport.Clone()
	submissionTransport.ResponseHeaderTimeout = 6 * time.Minute
	submissionHTTP := *client
	submissionHTTP.Transport = submissionTransport
	submissionHTTP.Timeout = 11 * time.Minute
	// Complete 1..500-member writes include fresh per-Task authorization and one
	// atomic commit. Keep their measured budget separate from ordinary requests.
	taskBatchHTTP := *client
	taskBatchHTTP.Timeout = 3 * time.Minute
	return &Client{origin: normalized, token: token, http: client, guideHTTP: &guideHTTP, submissionHTTP: &submissionHTTP, taskBatchHTTP: &taskBatchHTTP}, nil
}

func validateOrigin(raw string) (string, error) {
	bad := errors.New("WORKSTREAM_API_URL must be an HTTPS origin or loopback HTTP origin without credentials")
	if raw == "" || strings.ContainsAny(raw, " \t\r\n\x00") {
		return "", bad
	}
	u, err := url.Parse(raw)
	if err != nil || u.Opaque != "" || u.Host == "" || u.User != nil ||
		(u.Path != "" && u.Path != "/") || u.RawPath != "" || u.ForceQuery ||
		u.RawQuery != "" || u.Fragment != "" || strings.ContainsAny(raw, "?#") ||
		(u.Scheme != "https" && u.Scheme != "http") {
		return "", bad
	}
	host := u.Hostname()
	if host == "" || strings.ContainsAny(host, "\x00\r\n\t ") {
		return "", bad
	}
	if port := u.Port(); port != "" {
		n, err := strconv.Atoi(port)
		if err != nil || n < 1 || n > 65535 {
			return "", bad
		}
	}
	if u.Scheme == "http" {
		ip := net.ParseIP(host)
		if host != "localhost" && (ip == nil || !ip.IsLoopback()) {
			return "", bad
		}
	}
	return strings.TrimSuffix(raw, "/"), nil
}

func (c *Client) Profile(ctx context.Context) (Result[Profile], error) {
	var result Result[Profile]
	raw, err := c.request(ctx, http.MethodGet, "/api/v1/actors/me", "", nil)
	if err != nil {
		return result, err
	}
	return decodeProfile(raw)
}

func decodeProfile(raw json.RawMessage) (Result[Profile], error) {
	var result Result[Profile]
	value := Profile{Domains: []string{"contributor"}, AdminRoles: []string{}}
	err := decode(raw, &value, []string{
		"actor_profile_id", "actor_kind", "status", "display_name", "contact_email",
		"created_at", "updated_at", "last_seen_at",
	}, []string{"domains", "admin_roles"})
	_, validActorID := uuidIdentity(value.ActorProfileID)
	if err != nil || !validActorID || value.ActorKind != "human" || !validStatus(value.Status) ||
		len(value.Domains) != 1 || value.Domains[0] != "contributor" ||
		value.AdminRoles == nil ||
		!validTime(value.CreatedAt) || !validTime(value.UpdatedAt) ||
		(value.LastSeenAt != nil && !validTime(*value.LastSeenAt)) {
		return result, &Failure{Code: "invalid_api_response"}
	}
	return Result[Profile]{Raw: raw, Value: value}, nil
}

func (c *Client) UpdateProfile(ctx context.Context, update ProfileUpdate) (Result[Profile], error) {
	var result Result[Profile]
	if update.DisplayName != nil && !utf8.ValidString(*update.DisplayName) {
		return result, errors.New("profile fields must be valid UTF-8")
	}
	if update.DisplayName != nil && update.ClearDisplayName {
		return result, errors.New("cannot set and clear the same profile field")
	}
	fields := make(map[string]*string)
	if update.DisplayName != nil || update.ClearDisplayName {
		fields["display_name"] = update.DisplayName
	}
	if len(fields) == 0 {
		return result, errors.New("select at least one profile field")
	}
	body, err := json.Marshal(fields)
	if err != nil || len(body) > maxUpdateBytes {
		return result, errors.New("profile update exceeds the request size limit")
	}
	raw, err := c.request(ctx, http.MethodPatch, "/api/v1/actors/me", "", body)
	if err != nil {
		return result, err
	}
	result, err = decodeProfile(raw)
	if err != nil {
		var failure *Failure
		if errors.As(err, &failure) {
			// A malformed successful reply cannot establish the write outcome.
			failure.OutcomeUnknown = true
		}
	}
	return result, err
}

func (c *Client) AuthorizationContext(ctx context.Context, projectID string) (Result[AuthorizationContext], error) {
	var result Result[AuthorizationContext]
	if projectID == "" || !utf8.ValidString(projectID) || utf8.RuneCountInString(projectID) > 100 || strings.ContainsRune(projectID, '\x00') {
		return result, errors.New("PROJECT_ID must be a nonempty project selector of at most 100 characters")
	}
	query := url.Values{"project_id": {projectID}}.Encode()
	raw, err := c.request(ctx, http.MethodGet, "/api/v1/actors/me/authorization-context", query, nil)
	if err != nil {
		return result, err
	}
	var value AuthorizationContext
	err = decode(raw, &value, []string{
		"actor_profile_id", "status", "project_id", "admin_roles", "project_roles", "effective_action_ids",
	}, []string{"admin_roles", "project_roles", "effective_action_ids"})
	_, validActorID := uuidIdentity(value.ActorProfileID)
	returnedProject, validProjectID := uuidIdentity(value.ProjectID)
	selectedProject, validSelector := uuidIdentity(projectID)
	if err != nil || !validActorID || !validProjectID || !validSelector ||
		returnedProject != selectedProject || !validStatus(value.Status) ||
		value.AdminRoles == nil || value.ProjectRoles == nil || value.EffectiveActionIDs == nil {
		return result, &Failure{Code: "invalid_api_response"}
	}
	return Result[AuthorizationContext]{Raw: raw, Value: value}, nil
}

func validStatus(value string) bool {
	return value == "active" || value == "suspended" || value == "deactivated"
}

func validTime(value string) bool {
	parsed, err := time.Parse(time.RFC3339Nano, value)
	return err == nil && parsed.Year() >= 1
}

// Compare UUID values, not selector spelling. Keep the original selector on the
// wire; UUID normalization mirrors the backend's UUID selector resolution.
func uuidIdentity(value string) ([16]byte, bool) {
	var identity [16]byte
	value = strings.TrimPrefix(value, "urn:uuid:")
	if len(value) >= 2 && value[0] == '{' && value[len(value)-1] == '}' {
		value = value[1 : len(value)-1]
	}
	value = strings.ReplaceAll(value, "-", "")
	if len(value) != 32 {
		return identity, false
	}
	_, err := hex.Decode(identity[:], []byte(value))
	return identity, err == nil
}

func decode(raw json.RawMessage, value any, required, stringArrays []string) error {
	var fields map[string]json.RawMessage
	if err := jsonv2.Unmarshal(raw, &fields); err != nil || fields == nil {
		return errors.New("invalid object")
	}
	for _, key := range required {
		if _, ok := fields[key]; !ok {
			return errors.New("missing field")
		}
	}
	// JSON null decodes to a Go string's zero value. Inspect array members
	// explicitly so a malformed authority fact cannot become a success object.
	for _, key := range stringArrays {
		field, present := fields[key]
		if !present {
			continue // Optional profile arrays retain their schema defaults.
		}
		var members []*string
		if err := jsonv2.Unmarshal(field, &members); err != nil || members == nil {
			return errors.New("invalid string array")
		}
		for _, member := range members {
			if member == nil {
				return errors.New("null string array member")
			}
		}
	}
	return jsonv2.Unmarshal(raw, value, jsonv2.RejectUnknownMembers(true))
}

func (c *Client) safeMetadata(value string) bool {
	return !strings.Contains(strings.ToLower(value), strings.ToLower(c.token))
}

func (c *Client) safeMutationResponse(raw json.RawMessage) bool {
	// Decode escaped strings and preserve integer text before checking reflection.
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	for {
		token, err := decoder.Token()
		if err == io.EOF {
			return true
		}
		if err != nil {
			return false
		}
		switch value := token.(type) {
		case string:
			if !c.safeMetadata(value) || sameUUID(value, c.token) {
				return false
			}
		case json.Number:
			if !c.safeMetadata(value.String()) {
				return false
			}
		}
	}
}

func (c *Client) request(ctx context.Context, method, path, query string, body []byte) (json.RawMessage, error) {
	return c.requestWithKey(ctx, method, path, query, body, "", http.StatusOK)
}

func (c *Client) requestWithKey(ctx context.Context, method, path, query string, body []byte, key string, successStatus int) (json.RawMessage, error) {
	return c.requestWithResponseLimit(ctx, method, path, query, body, key, successStatus, maxResponseBytes)
}

func (c *Client) requestWithResponseLimit(ctx context.Context, method, path, query string, body []byte, key string, successStatus, responseLimit int) (json.RawMessage, error) {
	return c.requestWithClientAndResponseLimit(ctx, c.http, method, path, query, body, key, successStatus, responseLimit)
}

func (c *Client) requestWithClientAndResponseLimit(ctx context.Context, requestClient *http.Client, method, path, query string, body []byte, key string, successStatus, responseLimit int) (json.RawMessage, error) {
	return c.requestWithClientHeadersAndResponseLimit(ctx, requestClient, method, path, query, body, key, successStatus, responseLimit, nil, false)
}

func (c *Client) requestWithCanonicalPatch(ctx context.Context, path string, body []byte, key string, responseLimit int) (json.RawMessage, error) {
	return c.requestWithClientHeadersAndResponseLimit(ctx, c.http, http.MethodPatch, path, "", body, key, http.StatusOK, responseLimit, nil, true)
}

// requestWithIfMatch supplies only the public policy precondition header. The
// caller owns its exact value; the shared one-shot mutation transport owns it.
func (c *Client) requestWithIfMatch(ctx context.Context, path string, body []byte, key, ifMatch string, responseLimit int) (json.RawMessage, error) {
	return c.requestWithClientHeadersAndResponseLimit(ctx, c.http, http.MethodPut, path, "", body, key, http.StatusOK, responseLimit,
		http.Header{"If-Match": {ifMatch}}, false)
}

func (c *Client) requestWithClientHeadersAndResponseLimit(ctx context.Context, requestClient *http.Client, method, path, query string, body []byte, key string, successStatus, responseLimit int, headers http.Header, canonicalPatchError bool) (json.RawMessage, error) {
	raw, _, err := c.requestWithClientHeadersAndResponseHeaders(ctx, requestClient, method, path, query, body, key, successStatus, responseLimit, headers, canonicalPatchError)
	return raw, err
}

func (c *Client) requestWithClientHeadersAndResponseHeaders(ctx context.Context, requestClient *http.Client, method, path, query string, body []byte, key string, successStatus, responseLimit int, headers http.Header, canonicalPatchError bool) (json.RawMessage, http.Header, error) {
	mutation := method == http.MethodPatch || method == http.MethodPost || method == http.MethodPut
	var reader io.Reader
	contentType := ""
	if body != nil {
		reader = bytes.NewReader(body)
		contentType = "application/json"
	}
	response, err := c.openBodyRequest(ctx, requestClient, method, path, query, reader, int64(len(body)), key, "application/json", contentType, headers)
	if err != nil {
		return nil, nil, err
	}
	defer response.Body.Close()
	responseBody, err := io.ReadAll(io.LimitReader(response.Body, int64(responseLimit)+1))
	if err != nil || len(responseBody) > responseLimit {
		return nil, nil, &Failure{Code: "invalid_api_response", Status: response.StatusCode, OutcomeUnknown: mutation}
	}
	if response.StatusCode != successStatus {
		failure := c.responseFailure(method, response, responseBody)
		if canonicalPatchError && !canonicalMutationError(responseBody, response.Header.Get("Content-Type")) {
			var typed *Failure
			if errors.As(failure, &typed) {
				typed.OutcomeUnknown = true
			}
		}
		return nil, nil, failure
	}
	mediaType, _, err := mime.ParseMediaType(response.Header.Get("Content-Type"))
	if err != nil || mediaType != "application/json" || !jsontext.Value(responseBody).IsValid() {
		return nil, nil, &Failure{Code: "invalid_api_response", Status: response.StatusCode, CorrelationID: c.responseCorrelation(response), OutcomeUnknown: mutation}
	}
	return json.RawMessage(responseBody), response.Header.Clone(), nil
}

func (c *Client) openRequest(ctx context.Context, requestClient *http.Client, method, path, query string, body []byte, key, accept string) (*http.Response, error) {
	var reader io.Reader
	contentType := ""
	if body != nil {
		reader = bytes.NewReader(body)
		contentType = "application/json"
	}
	return c.openBodyRequest(ctx, requestClient, method, path, query, reader, int64(len(body)), key, accept, contentType, nil)
}

func (c *Client) openBodyRequest(ctx context.Context, requestClient *http.Client, method, path, query string, reader io.Reader, length int64, key, accept, contentType string, headers http.Header) (*http.Response, error) {
	mutation := method == http.MethodPatch || method == http.MethodPost || method == http.MethodPut
	target := c.origin + path
	if query != "" {
		target += "?" + query
	}
	req, err := http.NewRequestWithContext(ctx, method, target, reader)
	if err != nil {
		return nil, &Failure{Code: "invalid_request"}
	}
	if mutation {
		// NewRequest makes bytes.Reader bodies rewindable. Disable transport
		// replay after HTTP/2 GOAWAY/REFUSED_STREAM (or HTTP/1 connection
		// failure); write retries belong to the caller, even with a retry key.
		req.GetBody = nil
		// An absent body is also replayable in Go's HTTP/2 transport. Keep
		// zero-byte writes non-rewindable without inventing a request payload.
		if req.Body == nil || req.Body == http.NoBody {
			req.Body = io.NopCloser(bytes.NewReader(nil))
		}
	}
	// Additional headers are fixed by internal operations, never caller-selected
	// header names. Shared credential/content headers below cannot be overridden.
	for name, values := range headers {
		req.Header[name] = append([]string(nil), values...)
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("Accept", accept)
	req.Header.Set("Accept-Encoding", "identity")
	if key != "" {
		req.Header.Set("Idempotency-Key", key)
	}
	if reader != nil {
		req.ContentLength = length
		req.Header.Set("Content-Type", contentType)
	}
	response, err := requestClient.Do(req)
	if err != nil {
		return nil, &Failure{Code: "service_unavailable", OutcomeUnknown: mutation}
	}
	return response, nil
}

func (c *Client) responseCorrelation(response *http.Response) string {
	correlation := response.Header.Get("X-Correlation-ID")
	if !safeCorrelation.MatchString(correlation) || !c.safeMetadata(correlation) || sameUUID(correlation, c.token) {
		correlation = response.Header.Get("X-Request-ID")
		if !safeCorrelation.MatchString(correlation) || !c.safeMetadata(correlation) || sameUUID(correlation, c.token) {
			correlation = ""
		}
	}
	return correlation
}

type parsedApiError struct {
	Code                string
	Message             string
	CorrelationID       string
	Retryable           bool
	Violations          []Violation
	ViolationsTruncated bool
}

func parseCanonicalError(raw []byte, contentType string) (parsedApiError, bool) {
	var parsed parsedApiError
	mediaType, _, err := mime.ParseMediaType(contentType)
	if err != nil || mediaType != "application/json" {
		return parsed, false
	}
	var envelope struct {
		Error  json.RawMessage `json:"error"`
		Detail json.RawMessage `json:"detail"`
	}
	if decode(raw, &envelope, []string{"error"}, nil) != nil {
		return parsed, false
	}
	var value struct {
		Code                *string                    `json:"code"`
		Message             *string                    `json:"message"`
		Details             map[string]json.RawMessage `json:"details"`
		CorrelationID       *string                    `json:"correlation_id"`
		Retryable           *bool                      `json:"retryable"`
		Violations          []json.RawMessage          `json:"violations"`
		ViolationsTruncated *bool                      `json:"violations_truncated"`
	}
	if decode(envelope.Error, &value, []string{"code", "message", "details", "correlation_id", "retryable"}, nil) != nil ||
		value.Code == nil || *value.Code == "" || value.Message == nil || value.Details == nil ||
		value.CorrelationID == nil || !validUUID(*value.CorrelationID) || value.Retryable == nil {
		return parsed, false
	}
	parsed = parsedApiError{
		Code:          *value.Code,
		Message:       *value.Message,
		CorrelationID: *value.CorrelationID,
		Retryable:     *value.Retryable,
	}
	if value.ViolationsTruncated != nil {
		parsed.ViolationsTruncated = *value.ViolationsTruncated
	}
	for _, item := range value.Violations {
		var v struct {
			Path    []json.RawMessage `json:"path"`
			Code    *string           `json:"code"`
			Message *string           `json:"message"`
		}
		if decode(item, &v, []string{"path", "code", "message"}, nil) != nil ||
			v.Path == nil || v.Code == nil || *v.Code == "" || v.Message == nil || *v.Message == "" {
			return parsed, false
		}
		path := make([]any, 0, len(v.Path))
		for _, part := range v.Path {
			var text string
			var index int
			if jsonv2.Unmarshal(part, &text) == nil {
				path = append(path, text)
			} else if jsonv2.Unmarshal(part, &index) == nil && index >= 0 {
				path = append(path, index)
			} else {
				return parsed, false
			}
		}
		parsed.Violations = append(parsed.Violations, Violation{Path: path, Code: *v.Code, Message: *v.Message})
	}
	return parsed, true
}

func (c *Client) safeViolation(v Violation) bool {
	if !c.safeMetadata(v.Code) || !c.safeMetadata(v.Message) {
		return false
	}
	for _, part := range v.Path {
		if text, ok := part.(string); ok && !c.safeMetadata(text) {
			return false
		}
	}
	return true
}

func (c *Client) safeRetryAfter(response *http.Response) string {
	value := strings.TrimSpace(response.Header.Get("Retry-After"))
	if value == "" || len(value) > 64 || !c.safeMetadata(value) {
		return ""
	}
	for _, b := range []byte(value) {
		if b < 32 || b > 126 {
			return ""
		}
	}
	return value
}

func (c *Client) responseFailure(method string, response *http.Response, responseBody []byte) error {
	mutation := method == http.MethodPatch || method == http.MethodPost || method == http.MethodPut
	correlation := c.responseCorrelation(response)
	code := "api_error"
	knownEnvelope := false
	failure := &Failure{
		Code:          code,
		Status:        response.StatusCode,
		CorrelationID: correlation,
		RetryAfter:    c.safeRetryAfter(response),
	}
	if response.StatusCode >= 300 && response.StatusCode < 400 {
		failure.Code = "redirect_refused"
	} else if parsed, ok := parseCanonicalError(responseBody, response.Header.Get("Content-Type")); ok {
		knownEnvelope = true
		if safeCode.MatchString(parsed.Code) && c.safeMetadata(parsed.Code) {
			failure.Code = parsed.Code
		}
		if parsed.Message != "" && c.safeMetadata(parsed.Message) {
			failure.Message = parsed.Message
		}
		if failure.CorrelationID == "" && safeCorrelation.MatchString(parsed.CorrelationID) &&
			c.safeMetadata(parsed.CorrelationID) && !sameUUID(parsed.CorrelationID, c.token) {
			failure.CorrelationID = parsed.CorrelationID
		}
		failure.Retryable = parsed.Retryable
		failure.ViolationsTruncated = parsed.ViolationsTruncated
		for _, v := range parsed.Violations {
			if c.safeViolation(v) {
				failure.Violations = append(failure.Violations, v)
			}
		}
	} else {
		var envelope struct {
			Error struct {
				Code    string `json:"code"`
				Message string `json:"message"`
			} `json:"error"`
		}
		knownEnvelope = jsonv2.Unmarshal(responseBody, &envelope) == nil && envelope.Error.Code != ""
		if knownEnvelope && safeCode.MatchString(envelope.Error.Code) && c.safeMetadata(envelope.Error.Code) {
			failure.Code = envelope.Error.Code
		}
		if knownEnvelope && envelope.Error.Message != "" && c.safeMetadata(envelope.Error.Message) {
			failure.Message = envelope.Error.Message
		}
		if method == http.MethodPost || method == http.MethodPut {
			knownEnvelope = false
		}
	}
	// A complete API 4xx envelope is a known denial, independent of code
	// spelling/redaction. A gateway reply without it cannot prove rollback.
	failure.OutcomeUnknown = mutation && (response.StatusCode < 400 || response.StatusCode >= 500 || !knownEnvelope)
	return failure
}

// POST/PUT/PATCH writes need a complete public ApiError, not a gateway's
// code-shaped JSON. Profile PATCH deliberately retains its existing contract.
func canonicalMutationError(raw []byte, contentType string) bool {
	_, ok := parseCanonicalError(raw, contentType)
	return ok
}
