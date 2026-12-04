#!/bin/sh
# Respaldo diario de la base del CMS. Conserva los últimos 14.
set -eu
umask 077
dir="$HOME/cxrlosmp-cms/respaldos"
mkdir -p "$dir"
file="$dir/cms-$(date +%F).dump"
docker exec cxrlosmp-cms-db-1 pg_dump -U cms -d cms -Fc > "$file.tmp" </dev/null
test -s "$file.tmp"
mv "$file.tmp" "$file"
ls -1t "$dir"/cms-*.dump | tail -n +15 | xargs -r rm --
echo "Respaldo listo: $file"
