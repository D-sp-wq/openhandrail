package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/hex"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

func TestPreviewTransfer(t *testing.T) {
	frame := `{"jpeg":"` + strings.Repeat("A", 1600000) + `"}`
	body := `{"op":"preview","confirm":true}`
	local := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		received, err := io.ReadAll(r.Body)
		if err != nil || string(received) != body || r.URL.Path != "/api/v1/companion/message" ||
			r.Header.Get("Authorization") != "Bearer local" {
			t.Error("wrong request to local service")
		}
		io.WriteString(w, frame)
	}))
	defer local.Close()
	port, err := strconv.Atoi(strings.TrimPrefix(local.URL, "http://127.0.0.1:"))
	if err != nil {
		t.Fatal(err)
	}
	b := bridge{config: config{Port: port, Host: "desktop.test", Secret: "local"}, client: local.Client(), slots: make(chan struct{}, 1)}
	pub, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	signature := ed25519.Sign(key, []byte("OpenHandrail/mobile/v1\n"+body))
	for _, payload := range []string{body, body + " "} {
		req := httptest.NewRequest("POST", "/api/v1/mobile", bytes.NewBufferString(payload))
		req.Host = b.Host
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Device-Key", hex.EncodeToString(pub))
		req.Header.Set("X-Signature", hex.EncodeToString(signature))
		res := httptest.NewRecorder()
		b.ServeHTTP(res, req)
		if res.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("cache enabled")
		}
		if payload == body {
			if res.Code != 200 || res.Body.String() != frame {
				t.Fatal("missing or incomplete frame")
			}
		} else if res.Code != 401 || res.Body.Len() != 0 {
			t.Fatal("altered request was not rejected")
		}
	}
}
