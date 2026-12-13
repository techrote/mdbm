# MDBM in a browser

The browser edition runs the same Python workspace, Markdown engine, command registry, themes and cell compositor in a dedicated Pyodide WebAssembly worker. It does not start a remote terminal or send local documents to a server.

Run python tools/stage_web.py, then serve dist/web over HTTP on localhost. The first load downloads a pinned Pyodide runtime and Markdown dependencies. Browser-origin storage requires a secure context (HTTPS or localhost).

Import creates a UTF-8 copy in the worker's private virtual filesystem. Save and Save As update that copy. Download exports the current source, including its newline convention and UTF-8 BOM where present. The browser host limits documents to 4 MiB and durable workspace content to 24 MiB. An exclusive Web Lock and IndexedDB retain the browser workspace; additional tabs use a temporary workspace. If storage fails or is unavailable, the host reports this rather than claiming persistence. Export valuable documents. Updates replace only byte-identical shipped examples; edited copies and unsaved drafts are retained.

The native menus, document switcher, search, Markdown preview, themes, layout and read-only GitHub client remain available. Public GitHub reads use the browser network and its CORS/rate-limit rules. Slow GitHub reads can stall the worker (the surrounding page remains responsive). System trash, native subprocesses, OS workspace roots and desktop recovery archives are deliberately unavailable. Browser autosave is not a substitute for the native transactional recovery inventory. Browser shortcuts reserved by the host may require the ribbon or toolbar.

The source-pinned staging script bundles desktop data unchanged. The browser smoke checks actual Chromium execution, not a simulated rendering.
