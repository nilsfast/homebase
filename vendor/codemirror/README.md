# CodeMirror bundle

`src/homebase/server/static/codemirror.js` is built from this folder. The app itself has no build step; run this only to update CodeMirror or to export something new from `entry.js`:

```bash
cd vendor/codemirror && npm ci && npm run build
```
