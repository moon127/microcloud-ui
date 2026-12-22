# Third-party notices

microcloud-ui is MIT-licensed (see `../LICENSE`). The frontend bundles these
libraries, each under its own licence:

| Library | Version | Licence | Notes |
|---|---|---|---|
| React, React DOM | 19.x | MIT | |
| React Router | 8.5.4 | MIT | |
| uPlot | 1.6.32 | MIT | charts |
| yaml | 2.9.1 | ISC | YAML editor |
| qrcode-generator | 2.0.4 | MIT | QR codes for setting up two-factor sign-in (D99) |
| xterm.js (`@xterm/xterm`, `@xterm/addon-fit`) | 6.0.0 / 0.11.0 | MIT | terminal and text console |
| spice-html5 (`@spice-project/spice-html5`) | 0.2.1 | **LGPL-3.0-or-later** | VM graphical console. Used **unmodified** and loaded as a separate chunk (`VgaView-*.js`) only when a graphical console is opened (D24). Source: https://gitlab.freedesktop.org/spice/spice-html5 ; licence text: `node_modules/@spice-project/spice-html5/COPYING.LESSER`. You may replace this module with a modified version by rebuilding the frontend. |

## Dashboard Icons (the app templates' icons)

`frontend/public/template-icons/` holds icons from
[homarr-labs/dashboard-icons](https://github.com/homarr-labs/dashboard-icons) (commit
`a3b1928`), under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0). Each logo remains the trademark of its owner,
used here only to name the app a template deploys.
