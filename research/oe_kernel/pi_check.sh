#!/usr/bin/env bash
# Install checks on the Pi (config.yaml): today's code and a candidate's, built as arm64 test binaries by this
# harness's evaluator.py and timed on the Pi, 10 alternating rounds of its PI_BENCH on cores 0-1 under nice (the
# engine is on core 3, the recorder on core 2). Prints the best ns/op of each. Each harness links to this file.
# Usage: research/<harness>/pi_check.sh <program.go>   (PI=user@host to override the address)
set -euo pipefail
cd "$(dirname "$0")"
PI=${PI:-everett@192.168.0.109}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bench=$(~/.venvs/openevolve/bin/python - "$1" "$tmp" <<'EOF'
import re, sys
import evaluator as E
block = re.search(r"// EVOLVE-BLOCK-START\n(.*)// EVOLVE-BLOCK-END", open(sys.argv[1]).read(), re.S).group(1)
E._build(sys.argv[2] + "/base", None)
E._build(sys.argv[2] + "/cand", block)
print(E.PI_BENCH)
EOF
)
for d in base cand; do
  (cd "$tmp/$d" && GOOS=linux GOARCH=arm64 CGO_ENABLED=0 GOTOOLCHAIN=local ~/.local/go/bin/go test -c -o "$tmp/$d.test" .)
done
scp -q "$tmp/base.test" "$tmp/cand.test" "$PI:/tmp/"
ssh "$PI" 'for i in $(seq 10); do for d in base cand; do
    nice -n 10 taskset -c 0,1 /tmp/$d.test -test.run "^$" -test.bench "'"$bench"'" \
      -test.benchtime 300ms -test.cpu 1 | grep "^Benchmark" | sed "s/^/$d /"
  done; done; rm -f /tmp/base.test /tmp/cand.test' |
  awk '{k = $2 " " $1; if (!(k in m) || $4 < m[k]) m[k] = $4} END {for (k in m) print k, m[k], "ns/op"}' | sort
