// The optional LAN listener accepts one signed message format. It never
// proxies client-selected paths, methods, headers or cookies to the console.
package main

import (
	"bufio"
	"bytes"
	"crypto/ed25519"
	"crypto/tls"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"time"
)

type config struct {
	Relay, RelayCA                  string
	Listen, Host, Cert, Key, Secret string
	Port                            int
}

type bridge struct {
	config
	client *http.Client
	slots  chan struct{}
}

func (b *bridge) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	if r.Method != "POST" || r.RequestURI != "/api/v1/mobile" || r.Host != b.Host ||
		r.Header.Get("Origin") != "" || r.Header.Get("Content-Type") != "application/json" {
		w.WriteHeader(403)
		return
	}
	select {
	case b.slots <- struct{}{}:
		defer func() { <-b.slots }()
	default:
		w.WriteHeader(429)
		return
	}
	data, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 32<<10))
	if err != nil {
		w.WriteHeader(413)
		return
	}
	pub, err := hex.DecodeString(r.Header.Get("X-Device-Key"))
	if err != nil || len(pub) != ed25519.PublicKeySize {
		w.WriteHeader(401)
		return
	}
	sig, err := hex.DecodeString(r.Header.Get("X-Signature"))
	if err != nil || !ed25519.Verify(pub, append([]byte("OpenHandrail/mobile/v1\n"), data...), sig) {
		w.WriteHeader(401)
		return
	}
	req, err := http.NewRequestWithContext(r.Context(), "POST", "http://127.0.0.1:"+strconv.Itoa(b.Port)+"/api/v1/companion/message", bytes.NewReader(data))
	if err != nil {
		w.WriteHeader(500)
		return
	}
	req.Header.Set("Authorization", "Bearer "+b.Secret)
	req.Header.Set("X-Device-Key", hex.EncodeToString(pub))
	req.Header.Set("Content-Type", "application/json")
	resp, err := b.client.Do(req)
	if err != nil {
		w.WriteHeader(502)
		return
	}
	defer resp.Body.Close()
	w.WriteHeader(resp.StatusCode)
	io.Copy(w, io.LimitReader(resp.Body, 2<<20))
}

func run() error {
	// The parent passes the loopback secret through a private pipe. Closing
	// the pipe on normal exit or a crash also closes the network listener.
	input := bufio.NewReader(os.Stdin)
	line, err := input.ReadBytes('\n')
	if err != nil {
		return err
	}
	var cfg config
	if err = json.Unmarshal(line, &cfg); err != nil {
		return err
	}
	host, _, err := net.SplitHostPort(cfg.Listen)
	ip := net.ParseIP(host)
	if err != nil || ip.To4() == nil || !(ip.IsPrivate() || ip.IsLoopback()) || len(cfg.Secret) < 32 || cfg.Port < 1 || cfg.Port > 65535 {
		return fmt.Errorf("invalid listener configuration")
	}
	certificate, err := tls.LoadX509KeyPair(cfg.Cert, cfg.Key)
	if err != nil {
		return err
	}
	var listener net.Listener
	if cfg.Relay != "" {
		listener, err = openReverse(cfg, certificate)
	} else {
		listener, err = net.Listen("tcp4", cfg.Listen)
	}
	if err != nil {
		return err
	}
	defer listener.Close()
	client := &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{}, CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse }}
	defer client.CloseIdleConnections()
	server := &http.Server{
		Handler:     &bridge{cfg, client, make(chan struct{}, 32)},
		ReadTimeout: 6 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 20 * time.Second,
		MaxHeaderBytes: 8192, ErrorLog: log.New(io.Discard, "", 0),
		TLSConfig: &tls.Config{MinVersion: tls.VersionTLS13, Certificates: []tls.Certificate{certificate}},
	}
	go func() { io.Copy(io.Discard, input); server.Close() }()
	fmt.Println("ready")
	err = server.ServeTLS(listener, "", "")
	if err == http.ErrServerClosed {
		return nil
	}
	return err
}

func main() {
	if err := run(); err != nil {
		log.Fatal(err)
	}
}
