# UI sources

The components under `src/components/ui/` are copied from the MIT-licensed
[shadcn/ui](https://github.com/shadcn-ui/ui) repository, commit
`c1ead5c92572ce6e95dc7bb3221feaf2b3aa59a7`,
`apps/v4/registry/new-york-v4/ui/`.

The `cn` import is adapted to the local utility. Application-specific layout and
theme overrides live in `src/styles.css`. The upstream license is retained as
`SHADCN-LICENSE.md`.

React, Radix, icons, and CSS are bundled into the local `static/ui-shell.js` and
`static/ui-shell.css` files. The application does not require a runtime CDN.

Build from this directory with `npm ci` and `npm run build`. Run
`npm run typecheck` to check the component props. The existing FastAPI server
serves the built output; Node is needed only when rebuilding UI assets.
