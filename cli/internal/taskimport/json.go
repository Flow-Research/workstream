package taskimport

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	jsonv2 "encoding/json/v2"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

// ValidateJSON checks the canonical TaskImportDocument {"tasks": [...]} without
// rewriting its bytes.
func ValidateJSON(body []byte) (Conversion, error) {
	if len(body) == 0 || len(body) > MaxBytes {
		return Conversion{}, invalid(0, "document", "requires_1_to_8388608_bytes")
	}
	if !utf8.Valid(body) {
		return Conversion{}, invalid(0, "document", "requires_utf8_without_nul")
	}
	fields, err := jsonObject(body, map[string]bool{"tasks": true})
	if err != nil {
		return Conversion{}, invalid(0, "document", "invalid_json_document")
	}
	rawTasks, present := fields["tasks"]
	if !present {
		return Conversion{}, invalid(0, "tasks", "requires_1_to_500_rows")
	}
	var members []json.RawMessage
	if jsonv2.Unmarshal(rawTasks, &members) != nil || len(members) < 1 || len(members) > MaxRows {
		return Conversion{}, invalid(0, "tasks", "requires_1_to_500_rows")
	}
	seen := make(map[string]bool)
	for index, raw := range members {
		id, err := validateJSONRow(raw, index+1)
		if err != nil {
			return Conversion{}, err
		}
		if id != "" {
			if seen[id] {
				return Conversion{}, invalid(index+1, "external_task_id", "duplicate_external_task_id")
			}
			seen[id] = true
		}
	}
	sum := sha256.Sum256(body)
	return Conversion{Bytes: body, SHA256: "sha256:" + hex.EncodeToString(sum[:]), ByteCount: len(body), RowCount: len(members)}, nil
}

func jsonObject(raw []byte, allowed map[string]bool) (map[string]json.RawMessage, error) {
	var fields map[string]json.RawMessage
	if err := jsonv2.Unmarshal(raw, &fields); err != nil {
		return nil, err
	}
	if fields == nil {
		return nil, invalid(0, "object", "requires_object")
	}
	for field := range fields {
		if !allowed[field] {
			return nil, invalid(0, "object", "unknown_field")
		}
	}
	return fields, nil
}

func jsonString(raw []byte, nullable bool) (string, error) {
	if nullable && jsonNull(raw) {
		return "", nil
	}
	var value *string
	if err := jsonv2.Unmarshal(raw, &value); err != nil {
		return "", err
	}
	if value == nil {
		return "", invalid(0, "text", "requires_string")
	}
	return *value, nil
}

func jsonNull(raw []byte) bool { return bytes.Equal(bytes.TrimSpace(raw), []byte("null")) }

func validateJSONRow(raw []byte, index int) (string, error) {
	allowed := map[string]bool{
		"external_task_id": true, "title": true, "description": true, "task_type": true, "task_size": true,
		"difficulty": true, "skill_tags": true, "estimated_time_minutes": true,
		"acceptance_criteria": true, "rejection_criteria": true, "deadline_at": true,
	}
	fields, err := jsonObject(raw, allowed)
	if err != nil {
		return "", invalid(index, "row", "invalid_json_row")
	}
	var id string
	if raw, present := fields["external_task_id"]; present && !jsonNull(raw) {
		value, err := jsonString(raw, false)
		if err != nil || value == "" || !validText(value, 200, false) {
			return "", invalid(index, "external_task_id", "invalid_field")
		}
		if strings.TrimSpace(value) != value || strings.IndexFunc(value, unicode.IsControl) >= 0 {
			return "", invalid(index, "external_task_id", "ambiguous_external_task_id")
		}
		id = value
	}
	for _, field := range []struct {
		name     string
		maximum  int
		required bool
	}{
		{"title", 255, true}, {"description", 50000, true},
		{"task_type", 80, false}, {"difficulty", 80, false},
		{"acceptance_criteria", 50000, false}, {"rejection_criteria", 50000, false},
	} {
		raw, present := fields[field.name]
		if !present && !field.required {
			continue
		}
		value, err := jsonString(raw, !field.required)
		if err != nil || !validText(value, field.maximum, field.required) {
			return "", invalid(index, field.name, "invalid_field")
		}
	}
	if raw, present := fields["deadline_at"]; present && !jsonNull(raw) {
		value, err := jsonString(raw, false)
		if err != nil || !validDeadline(value) {
			return "", invalid(index, "deadline_at", "invalid_deadline")
		}
	}
	if raw, present := fields["task_size"]; present {
		size, err := jsonString(raw, false)
		if err != nil || (size != "small" && size != "medium" && size != "large") {
			return "", invalid(index, "task_size", "invalid_task_size")
		}
	}
	if raw, present := fields["skill_tags"]; present {
		var tags []*string
		if jsonv2.Unmarshal(raw, &tags) != nil || tags == nil || len(tags) > 100 {
			return "", invalid(index, "skill_tags", "invalid_skill_tags")
		}
		for _, tag := range tags {
			if tag == nil || !validText(*tag, 200, true) {
				return "", invalid(index, "skill_tags", "invalid_skill_tag")
			}
		}
	}
	if raw, present := fields["estimated_time_minutes"]; present && !jsonNull(raw) {
		raw = bytes.TrimSpace(raw)
		// Pydantic's strict integer excludes JSON decimal/exponent notation.
		for _, digit := range raw {
			if digit < '0' || digit > '9' {
				return "", invalid(index, "estimated_time_minutes", "invalid_minutes")
			}
		}
		minutes, err := strconv.Atoi(string(raw))
		if err != nil || minutes < 1 || minutes > 525600 {
			return "", invalid(index, "estimated_time_minutes", "invalid_minutes")
		}
	}
	return id, nil
}
