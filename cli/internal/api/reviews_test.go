package api

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

func TestReviewClientEndpointsAndDownload(t *testing.T) {
	projectID := "0194f0f0-0000-7000-8000-000000000000"
	leaseID := "0194f0f0-0000-7000-8000-000000000001"
	idemKey := "0194f0f0-0000-7000-8000-000000000002"
	packetID := "0194f0f0-0000-7000-8000-000000000003"
	queueEntryID := "0194f0f0-0000-7000-8000-000000000004"

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/v1/reviews/current":
			if r.URL.Query().Get("project_id") != projectID {
				t.Fatalf("missing project_id query param")
			}
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"selection":"none"}`))
		case "/api/v1/reviews/claim":
			if r.Header.Get("Idempotency-Key") != idemKey {
				t.Fatalf("missing Idempotency-Key")
			}
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusCreated)
			_, _ = w.Write([]byte(`{"lease_id":"` + leaseID + `"}`))
		case "/api/v1/reviews/leases/" + leaseID + "/packet/submission":
			w.Header().Set("Content-Type", "application/zip")
			w.Header().Set("X-Workstream-Review-Packet-Id", packetID)
			_, _ = w.Write([]byte("PK\x03\x04test-zip-bytes"))
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()

	client, err := New(server.URL, "test-token")
	if err != nil {
		t.Fatalf("New client: %v", err)
	}
	cur, err := client.ReviewCurrent(context.Background(), projectID)
	if err != nil || string(cur.Raw) != `{"selection":"none"}` {
		t.Fatalf("ReviewCurrent failed: %v (%s)", err, string(cur.Raw))
	}
	claimed, err := client.ReviewClaim(context.Background(), idemKey, queueEntryID, projectID)
	if err != nil || len(claimed.Raw) == 0 {
		t.Fatalf("ReviewClaim failed: %v", err)
	}
	outPath := filepath.Join(t.TempDir(), "sub.zip")
	receipt, err := client.DownloadReviewSubmission(context.Background(), leaseID, outPath)
	if err != nil {
		t.Fatalf("DownloadReviewSubmission failed: %v", err)
	}
	if receipt.PacketID != packetID || receipt.Bytes != 18 {
		t.Fatalf("unexpected download receipt: %+v", receipt)
	}
	data, err := os.ReadFile(outPath)
	if err != nil || string(data) != "PK\x03\x04test-zip-bytes" {
		t.Fatalf("unexpected downloaded bytes: %q (%v)", string(data), err)
	}
}
