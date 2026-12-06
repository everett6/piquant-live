package main

import "testing"

func TestSchwabAuthCodeDecodesPastedCallbackOnce(t *testing.T) {
	const want = "C0.b2F1dGgy.abc@"
	for _, in := range []string{
		"https://127.0.0.1/?code=C0.b2F1dGgy.abc%40&session=xyz",
		"  C0.b2F1dGgy.abc%40 ",
		"C0.b2F1dGgy.abc@",
	} {
		if got := schwabAuthCode(in); got != want {
			t.Errorf("schwabAuthCode(%q) = %q, want %q", in, got, want)
		}
	}
	if got := schwabAuthCode("bad%zz"); got != "bad%zz" {
		t.Errorf("undecodable input changed: %q", got)
	}
}
