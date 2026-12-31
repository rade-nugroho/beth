#!/bin/sh
# Downloads the official fixtures (945 MB) into tests/execution-spec-tests/fixtures and unpacks the kinds
# Beth runs (about 12 GB).
set -eu
cd "$(dirname "$0")"
sum=46bd48fb71a23da084218fe856fe442ab0c8d00c85c1c1aead0d2a965804fd24
file=fixtures.tar.gz
if [ -d fixtures ]; then echo "fixtures/ already exists"; exit 0; fi
curl -fL --proto '=https' -o "$file" "https://github.com/ethereum/execution-specs/releases/download/tests%40v21.0.3/$file"
echo "$sum  $file" | shasum -a 256 -c
tar -xzf "$file" fixtures/state_tests fixtures/blockchain_tests fixtures/blockchain_tests_engine fixtures/blockchain_tests_engine_reorg
rm "$file"
