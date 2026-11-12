#!/usr/bin/env bash
# Strata on a Mac for jev-harness: strata-mlx (yibie/strata-mlx, the MLX engine) driven by Strata's own server
# (Niko1221/Strata serve/server.py), serving Qwen3.8-Flash-Next Coder (ISTA-DASLab, IQ1_M, 58.4 GB) on
# http://127.0.0.1:8083/v1 - the address config.local.yaml's `strata` provider uses, as on the Windows PC.
#
#   mac/setup_strata_mlx.sh            # everything; each step is skipped when it is already done
#   mac/start_strata.sh                # afterwards: start the server
#   python mac/bench_strata.py         # decode and prefill speeds through the API
#
# Settings (environment):
#   STRATA_DATA     where the model files go (default ~/Strata-data; needs ~65 GB free)
#   STRATA_MLX_DIR  a strata-mlx checkout (default: ../strata-mlx beside this repo, cloned if missing)
#   STRATA_SRC_DIR  a Strata checkout, for its server and tokenizer tool (default: ../strata-src, cloned if missing)
#   STRATA_MODEL    coder (default) | q2_0 | iq3_s  (q2_0 and iq3_s are the files strata-mlx itself was measured with)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
DATA="${STRATA_DATA:-$HOME/Strata-data}"
MLX="${STRATA_MLX_DIR:-$(dirname "$REPO")/strata-mlx}"
SRC="${STRATA_SRC_DIR:-$(dirname "$REPO")/strata-src}"
MODEL="${STRATA_MODEL:-coder}"

say()  { printf '\n== %s\n' "$*"; }
ok()   { printf '   ok: %s\n' "$*"; }
fail() { printf '   FAILED: %s\n' "$*" >&2; exit 1; }

# The files, at the revisions Strata's setup.py pins, with its sizes and SHA-256 (setup.py HF_REVISIONS / CODER_FILES).
case "$MODEL" in
  coder)
    REPO_ID="ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-Coder-GGUF"; REV="5348543e0147355ac9cbcb031184a3546350988e"
    SUB="IQ1_M"; NAME="qwen3.8-flash-next-coder"
    FILES=("Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00001-of-00002.gguf" "Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00002-of-00002.gguf")
    SIZES=(29608446496 28800138432)
    SHAS=(e11083ba855e7666b48ea3f2db6a9c3a20c18751a012cc24f948de91b7087fad 316b46f3a2dbd68c900f43136ab9449f9dcc3725dfd8c794847c204bc161e113)
    ;;
  *) fail "STRATA_MODEL=$MODEL: only 'coder' is wired up in this script so far" ;;
esac
MODEL_DIR="$DATA/models/$NAME"
URL="${HF_ENDPOINT:-https://huggingface.co}/$REPO_ID/resolve/$REV/$SUB"

# ---- 1. this Mac
say "1. checking this Mac"
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || fail "this needs an Apple Silicon Mac"
command -v uv >/dev/null || fail "uv is missing: https://docs.astral.sh/uv/ (curl -LsSf https://astral.sh/uv/install.sh | sh)"
RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
ok "$(sysctl -n machdep.cpu.brand_string), ${RAM_GB} GB, macOS $(sw_vers -productVersion)"
mkdir -p "$MODEL_DIR"
FREE_GB=$(df -g "$DATA" | awk 'NR==2 {print $4}')
ok "${FREE_GB} GB free at $DATA"

# ---- 2. the code
say "2. strata-mlx and Strata's server"
[ -d "$MLX/.git" ] || git clone https://github.com/yibie/strata-mlx.git "$MLX"
[ -d "$SRC/.git" ] || git clone --depth 1 https://github.com/Niko1221/Strata.git "$SRC"
(cd "$MLX" && uv sync --python 3.12)
ok "strata-mlx: $(git -C "$MLX" log -1 --format='%h %cd' --date=short)"
[ -x "$SRC/.venv/bin/python" ] || uv venv --python 3.12 "$SRC/.venv"
uv pip install --python "$SRC/.venv/bin/python" -q -r "$SRC/requirements.txt"
ok "Strata: $(git -C "$SRC" log -1 --format='%h %cd' --date=short)"

# ---- 3. the model (resumable; checked against Strata's pinned sizes and SHA-256)
say "3. the model: $REPO_ID ($SUB)"
for i in "${!FILES[@]}"; do
  f="$MODEL_DIR/${FILES[$i]}"
  if [ -f "$f.ok" ]; then ok "${FILES[$i]} already downloaded and checked"; continue; fi
  have=$( [ -f "$f" ] && stat -f %z "$f" || echo 0 )
  if [ "$have" != "${SIZES[$i]}" ]; then
    printf '   downloading %s (%.1f GB)\n' "${FILES[$i]}" "$(echo "${SIZES[$i]} / 1000000000" | bc -l)"
    curl -fL --retry 20 --retry-all-errors --retry-delay 5 -C - -o "$f" "$URL/${FILES[$i]}"
  fi
  [ "$(stat -f %z "$f")" = "${SIZES[$i]}" ] || fail "${FILES[$i]} has the wrong size; delete it and run again"
  printf '   checking SHA-256 of %s ...\n' "${FILES[$i]}"
  [ "$(shasum -a 256 "$f" | cut -d' ' -f1)" = "${SHAS[$i]}" ] || fail "${FILES[$i]} does not match its SHA-256; delete it and run again"
  touch "$f.ok"; ok "${FILES[$i]}"
done
SHARD1="$MODEL_DIR/${FILES[0]}"

# ---- 4. the draft head (4.9 GB of the original checkpoint, by range requests; each tensor checked)
say "4. the draft head (MTP)"
MTP="$DATA/mtp"
if [ -f "$MTP/mtp-manifest.json" ] && "$MLX/.venv/bin/python" "$MLX/tools/mtp_fetch.py" verify --out "$MTP" >/dev/null 2>&1; then   # (verify alone passes on a missing folder)
  ok "already fetched: $MTP"
else
  "$MLX/.venv/bin/python" "$MLX/tools/mtp_fetch.py" fetch --out "$MTP"
  ok "$MTP"
fi

# ---- 5. the tokenizer (Strata's server tokenizes; strata-mlx takes token ids)
say "5. the tokenizer"
TOK="$DATA/tokenizer/$NAME"
if [ -f "$TOK/tokenizer/vocab.json" ] && [ -f "$TOK/tokenizer/chat_template.jinja" ]; then
  ok "already written: $TOK/tokenizer"
else
  mkdir -p "$TOK"
  "$SRC/.venv/bin/python" "$SRC/tools/strata_tokenizer.py" --gguf "$SHARD1" --out "$TOK"
  ok "$TOK/tokenizer"
fi

# ---- 6. the server's config (written by hand, as strata-mlx's README says: Strata's setup.py does not do Macs)
say "6. the server config"
CFG="$DATA/strata-mlx-$NAME.json"
"$SRC/.venv/bin/python" - "$CFG" "$MLX/strata-mlx" "$SHARD1" "$MTP" "$TOK/tokenizer" "$NAME" "$DATA/logs" <<'PY'
import json, sys
from pathlib import Path
cfg, exe, shard1, mtp, tok, name, logs = sys.argv[1:]
Path(logs).mkdir(parents=True, exist_ok=True)
old = json.loads(Path(cfg).read_text()) if Path(cfg).exists() else {}
new = {"exe": exe, "args": ["--native", shard1, "--mtp", mtp, "--max-context", "131072"],
       "cwd": str(Path(exe).parent), "tokenizer": tok, "model_name": name,
       "log": str(Path(logs) / "strata-mlx.log"), "port": 8083, "open_browser": False}
# keep any key the person added (a "sampling" block, "api_key", ...)
Path(cfg).write_text(json.dumps({**old, **new}, indent=1))
print("   ok:", cfg)
PY

say "done"
echo "   start it:     mac/start_strata.sh            (OpenAI API on http://127.0.0.1:8083/v1, model \"$NAME\")"
echo "   measure it:   .venv/bin/python mac/bench_strata.py"
