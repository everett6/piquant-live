package collect

import (
	"bufio"
	"bytes"
	"io"
	"net"
	"testing"
)

func TestWSAcceptMatchesRFCExample(t *testing.T) {
	if got := wsAccept("dGhlIHNhbXBsZSBub25jZQ=="); got != "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" {
		t.Fatal(got)
	}
}

// Server frames are unmasked: fin/op byte, length byte, payload.
func srvFrame(fin bool, op byte, p string) []byte {
	b := op
	if fin {
		b |= 0x80
	}
	return append([]byte{b, byte(len(p))}, p...)
}

func readMsgs(t *testing.T, frames ...[]byte) []string {
	c1, c2 := net.Pipe()
	defer c1.Close()
	go io.Copy(io.Discard, c2) // swallow pongs
	w := &wsConn{conn: c1, br: bufio.NewReader(bytes.NewReader(bytes.Join(frames, nil)))}
	var out []string
	for {
		m, err := w.ReadMessage(0)
		if err != nil {
			return append(out, "err")
		}
		out = append(out, string(m))
	}
}

func TestRecorderNeverSplicesMessages(t *testing.T) {
	cases := []struct {
		name   string
		frames [][]byte
		want   []string
	}{
		{"fragmented with ping inside", [][]byte{srvFrame(false, 1, "ab"), srvFrame(true, 9, "p"), srvFrame(true, 0, "cd")}, []string{"abcd", "err"}},
		{"new message restarts", [][]byte{srvFrame(false, 1, "ab"), srvFrame(true, 1, "cd")}, []string{"cd", "err"}},
		{"stray continuation dropped", [][]byte{srvFrame(true, 0, "z"), srvFrame(true, 1, "ok")}, []string{"ok", "err"}},
		{"unfinished ping refused", [][]byte{srvFrame(false, 9, "p"), srvFrame(true, 1, "x")}, []string{"err"}},
	}
	for _, c := range cases {
		if got := readMsgs(t, c.frames...); len(got) != len(c.want) || got[0] != c.want[0] {
			t.Errorf("%s: got %q, want %q", c.name, got, c.want)
		}
	}
}
