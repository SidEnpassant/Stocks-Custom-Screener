#!/usr/bin/env bash
# Pull or push one of the data sets kept as assets on the `data` release.
#
#   data.sh pull core|intraday|live      fetch and unpack, or start empty if absent
#   data.sh push core|intraday|live      pack and replace the asset in place
#
# Release assets, not commits: a scan rewrites ~132 MB of per-symbol history files
# every evening, which git would keep forever. See _data.md.
#
# Three sets, not two, because they change at very different rates:
#   core      the daily history. One upload a night.
#   intraday  recent sessions of ticks. One upload at the end of each recorder leg.
#   live      today's ticks and today's scan table only. Uploaded every few minutes
#             during the session, which is the whole reason the dashboard is not
#             hours stale. Keeping it separate is what keeps that upload ~10 MB
#             instead of the couple of hundred the full archive would cost.
set -euo pipefail

action=${1:?usage: data.sh pull|push core|intraday|live}
what=${2:?usage: data.sh pull|push core|intraday|live}
tag=data

# IST, because the trading day is what names these files, not the runner's UTC clock
today=$(TZ=Asia/Kolkata date +%F)

case "$what" in
  # data/raw is deliberately absent: 159 MB the scan can download again.
  core)     paths=(history results backtest factors.parquet index_history.parquet
                   match_history.parquet forward_test.parquet) ;;
  intraday) paths=(intraday) ;;
  live)     paths=() ;;
  *) echo "unknown set: $what" >&2; exit 2 ;;
esac

case "$action" in
  pull)
    mkdir -p data/intraday
    for asset in "$what.tar.gz"; do
      if gh release download "$tag" --pattern "$asset" --dir . --clobber 2>/dev/null; then
        tar -xzf "$asset" && rm -f "$asset"
        echo "unpacked $asset"
      else
        # First ever run, or nothing published yet. Not an error: the scanner
        # backfills and the recorder simply starts a new history.
        echo "no $asset on release '$tag' yet; starting empty"
      fi
    done
    # today's work always lands on top of the archive, never under it
    if [ "$what" = "intraday" ]; then
      if gh release download "$tag" --pattern "live.tar.gz" --dir . --clobber 2>/dev/null; then
        tar -xzf live.tar.gz && rm -f live.tar.gz
        echo "unpacked live.tar.gz"
      fi
    fi
    ;;
  push)
    if [ "$what" = "live" ]; then
      present=()
      for f in "data/intraday/ticks-$today.parquet" "data/intraday/scan-$today.parquet"; do
        [ -f "$f" ] && present+=("$f")
      done
    else
      present=()
      for p in "${paths[@]}"; do
        [ -e "data/$p" ] && present+=("data/$p")
      done
    fi
    if [ ${#present[@]} -eq 0 ]; then
      echo "nothing to store for $what" >&2
      exit 0
    fi
    tar -czf "$what.tar.gz" "${present[@]}"
    ls -lh "$what.tar.gz" | awk '{print $5, $9}'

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
