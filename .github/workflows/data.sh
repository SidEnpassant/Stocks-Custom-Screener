#!/usr/bin/env bash
# Pull or push one of the data tarballs kept as assets on the `data` release.
#
#   data.sh pull core|intraday     fetch and unpack, or start empty if absent
#   data.sh push core|intraday     pack and replace the asset in place
#
# Release assets, not commits: a scan rewrites ~132 MB of per-symbol history files
# every evening, which git would keep forever. See _data.md.
set -euo pipefail

action=${1:?usage: data.sh pull|push core|intraday}
what=${2:?usage: data.sh pull|push core|intraday}
tag=data

case "$what" in
  # data/raw is deliberately absent: 159 MB the scan can download again.
  core)     paths=(history results backtest factors.parquet index_history.parquet
                   match_history.parquet forward_test.parquet) ;;
  intraday) paths=(intraday) ;;
  *) echo "unknown set: $what" >&2; exit 2 ;;
esac

case "$action" in
  pull)
    mkdir -p data
    if gh release download "$tag" --pattern "$what.tar.gz" --dir . --clobber 2>/dev/null; then
      tar -xzf "$what.tar.gz"
      rm -f "$what.tar.gz"
      echo "unpacked $what.tar.gz"
    else
      # First ever run, or the asset was removed. Not an error: the scanner
      # backfills, and the recorder simply starts a new history.
      echo "no $what.tar.gz on release '$tag' yet; starting empty"
    fi
    ;;
  push)
    present=()
    for p in "${paths[@]}"; do
      [ -e "data/$p" ] && present+=("data/$p")
    done
    if [ ${#present[@]} -eq 0 ]; then
      echo "nothing to store for $what" >&2
      exit 0
    fi
    tar -czf "$what.tar.gz" "${present[@]}"
    ls -lh "$what.tar.gz"

    # The release holds data, not code, so it is a prerelease and never "latest".
    gh release view "$tag" >/dev/null 2>&1 || \
      gh release create "$tag" --prerelease --notes \
        "Scanner data. Replaced automatically; not a code release." --title "data"
    gh release upload "$tag" "$what.tar.gz" --clobber
    rm -f "$what.tar.gz"
    echo "stored $what.tar.gz"
    ;;
  *) echo "unknown action: $action" >&2; exit 2 ;;
esac
