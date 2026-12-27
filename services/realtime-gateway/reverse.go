package main

// Outbound connections terminate in this gateway's TLS server. No local TCP
// destination, control URL or application key can be selected by the relay.
import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"io"
	"net"
	"os"
	"time"
)

type reverseListener struct {
	address  net.Addr
	ctx      context.Context
	cancel   context.CancelFunc
	incoming chan net.Conn
}

func (r *reverseListener) Addr() net.Addr { return r.address }
func (r *reverseListener) Close() error   { r.cancel(); return nil }
func (r *reverseListener) Accept() (net.Conn, error) {
	select {
	case conn := <-r.incoming:
		return conn, nil
	case <-r.ctx.Done():
		return nil, net.ErrClosed
	}
}

func openReverse(cfg config, cert tls.Certificate) (net.Listener, error) {
	host, _, err := net.SplitHostPort(cfg.Relay)
	if err != nil || host == "" {
		return nil, errors.New("invalid relay endpoint")
	}
	conf := &tls.Config{MinVersion: tls.VersionTLS13, ServerName: host, Certificates: []tls.Certificate{cert}}
	if cfg.RelayCA != "" {
		pem, err := os.ReadFile(cfg.RelayCA)
		if err != nil {
			return nil, err
		}
		conf.RootCAs = x509.NewCertPool()
		if !conf.RootCAs.AppendCertsFromPEM(pem) {
			return nil, errors.New("invalid relay CA")
		}
	}
	dialer := tls.Dialer{NetDialer: &net.Dialer{Timeout: 7 * time.Second}, Config: conf}
	dial := func(ctx context.Context) (net.Conn, error) {
		deadline, cancel := context.WithTimeout(ctx, 9*time.Second)
		defer cancel()
		c, err := dialer.DialContext(deadline, "tcp", cfg.Relay)
		if err != nil {
			return nil, err
		}
		c.SetDeadline(time.Now().Add(5 * time.Second))
		var ack [1]byte
		if _, err = io.ReadFull(c, ack[:]); err != nil || ack[0] != 'R' {
			c.Close()
			return nil, errors.New("relay rejected desktop certificate")
		}
		return c, nil
	}
	ctx, cancel := context.WithCancel(context.Background())
	first, err := dial(ctx)
	if err != nil {
		cancel()
		return nil, err
	}
	listener := &reverseListener{first.LocalAddr(), ctx, cancel, make(chan net.Conn)}
	worker := func(conn net.Conn) {
		for ctx.Err() == nil {
			if conn == nil {
				var err error
				conn, err = dial(ctx)
				if err != nil {
					select {
					case <-ctx.Done():
						return
					case <-time.After(3 * time.Second):
					}
					continue
				}
			}
			conn.SetDeadline(time.Now().Add(45 * time.Second))
			var start [1]byte
			if _, err := io.ReadFull(conn, start[:]); err == nil && start[0] == 'G' {
				conn.SetDeadline(time.Time{})
				select {
				case listener.incoming <- conn:
				case <-ctx.Done():
					conn.Close()
					return
				}
			} else {
				conn.Close()
			}
			conn = nil
		}
	}
	go worker(first)
	for i := 0; i < 5; i++ {
		go worker(nil)
	}
	return listener, nil
}
