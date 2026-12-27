// Single-desktop rendezvous. The public port carries opaque phone-to-PC TLS.
// No application routing, authentication secrets or desktop private keys here.
package main

import (
	"bytes"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"os"
	"time"
)

func serve(listener net.Listener, limit int, handle func(net.Conn)) {
	slots := make(chan struct{}, limit)
	for {
		c, err := listener.Accept()
		if err != nil {
			return
		}
		select {
		case slots <- struct{}{}:
			go func() { defer func() { <-slots }(); handle(c) }()
		default:
			c.Close()
		}
	}
}

func main() {
	public := flag.String("public", ":9443", "phone TLS passthrough listener")
	control := flag.String("control", ":9444", "desktop mTLS listener")
	crt := flag.String("cert", "", "relay TLS certificate chain")
	key := flag.String("key", "", "relay TLS key")
	pc := flag.String("desktop-cert", "", "public desktop leaf certificate to pin")
	flag.Parse()
	raw, err := os.ReadFile(*pc)
	if err != nil {
		log.Fatal(err)
	}
	block, _ := pem.Decode(raw)
	if block == nil || block.Type != "CERTIFICATE" {
		log.Fatal("desktop certificate required")
	}
	desktop, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		log.Fatal(err)
	}
	relay, err := tls.LoadX509KeyPair(*crt, *key)
	if err != nil {
		log.Fatal(err)
	}
	if bytes.Equal(relay.Certificate[0], desktop.Raw) {
		log.Fatal("use independent desktop and relay certificates")
	}
	cfg := &tls.Config{Certificates: []tls.Certificate{relay}, MinVersion: tls.VersionTLS13, ClientAuth: tls.RequireAnyClientCert,
		VerifyConnection: func(s tls.ConnectionState) error {
			if len(s.PeerCertificates) == 0 || !s.PeerCertificates[0].Equal(desktop) ||
				time.Now().Before(desktop.NotBefore) || time.Now().After(desktop.NotAfter) {
				return errors.New("unregistered desktop")
			}
			return nil
		}}
	back, err := tls.Listen("tcp", *control, cfg)
	if err != nil {
		log.Fatal(err)
	}
	front, err := net.Listen("tcp", *public)
	if err != nil {
		log.Fatal(err)
	}
	idle := make(chan net.Conn)
	go serve(back, 24, func(c net.Conn) {
		c.SetDeadline(time.Now().Add(6 * time.Second))
		if _, err := c.Write([]byte{'R'}); err != nil {
			c.Close()
			return
		}
		select {
		case idle <- c:
		case <-time.After(30 * time.Second):
			c.Close()
		}
	})
	fmt.Println("ready")
	serve(front, 48, func(phone net.Conn) {
		defer phone.Close()
		timeout := time.After(3 * time.Second)
		for {
			select {
			case c := <-idle:
				c.SetDeadline(time.Now().Add(4 * time.Second))
				if _, err := c.Write([]byte{'G'}); err != nil {
					c.Close()
					continue
				}
				defer c.Close()
				until := time.Now().Add(30 * time.Minute)
				phone.SetDeadline(until)
				c.SetDeadline(until)
				go func() { io.Copy(c, phone); c.Close() }()
				io.Copy(phone, c)
				return
			case <-timeout:
				return
			}
		}
	})
}
