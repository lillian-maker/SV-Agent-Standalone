#!/bin/sh
set -eu

raw="${REM_WEB_FRAME_ANCESTORS:-'none'}"
out="/usr/share/nginx/html/embed-config.json"

json_items=""
for token in $raw; do
  case "$token" in
    https://*|http://*)
      # Strip trailing slashes and quotes; emit only strict origin strings.
      clean=$(printf '%s' "$token" | tr -d "\"';")
      clean="${clean%/}"
      case "$clean" in
        *\**|*\?*|*\#*)
          ;;
        https://*|http://*)
          if [ -n "$json_items" ]; then
            json_items="${json_items},\"${clean}\""
          else
            json_items="\"${clean}\""
          fi
          ;;
      esac
      ;;
  esac
done

printf '{"allowed_frame_ancestors":[%s]}\n' "$json_items" > "$out"
