#!/bin/bash
# The source tree of proofs/lean, as one hash: sha256 of `git ls-files -s` (mode, blob id, path) over every tracked file
# outside evidence/ and README.md (whose results table is written after the run). A run's run-info.txt records it; recompute it in any checkout to see the run was made on this tree.
cd "$(dirname "$0")/.." && git ls-files -s -- . ':!evidence' ':!README.md' | sha256sum | cut -c1-64
