#!/bin/sh
# Rebuilds ui/static/ from GOV.UK Frontend 6.3.0. Run from ui/frontend/ after `npm install`.
# The output is committed: the app and the Docker image never need Node.
set -e
G=node_modules/govuk-frontend/dist/govuk
npx sass --pkg-importer=node --style=compressed --no-source-map app.scss ../static/app.css
mkdir -p ../static/govuk/assets/images
cp "$G/govuk-frontend.min.js" ../static/govuk/
# Images the components use (not the fonts, not the GOV.UK icons and crest: we use our own).
cp "$G/assets/images/govuk-icon-mask.svg" ../static/govuk/assets/images/ 2>/dev/null || true
echo "Built ../static/app.css ($(wc -c < ../static/app.css) bytes) and copied govuk-frontend.min.js"
