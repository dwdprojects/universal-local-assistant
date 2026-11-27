# Arsitektur Modul Command VS Code Extension (`extension/src/commands/`)

Dokumen ini menjelaskan pemecahan `extension/src/extension.ts` (sebelumnya 1.974 baris) menjadi *composition root* tipis (~270 baris) dan 7 modul command yang masing-masing fokus pada satu domain.

## Struktur File

| File | Tanggung Jawab |
|---|---|
| [types.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/types.ts) | Kontrak `FlagConfig` dan `ExtensionRuntime` yang di-inject ke seluruh modul command tanpa ketergantungan sirkular. |
| [knowledgeCommands.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/knowledgeCommands.ts) | `Sync Knowledge`, `Teach Me Something (/learn)`, `Switch Language`, `Show SDK Versions`, `What's New`, & `Pull Remote Knowledge (GitHub)`. |
| [brainOsCommands.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/brainOsCommands.ts) | Manajemen cache Brain lokal (`Manage Brain & Cache`) & penjelajah folder OS (`Browse OS Folder`). |
| [modelEngineCommands.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/modelEngineCommands.ts) | Picker model Ollama adaptif hardware, auto-detect upgrade spek laptop, `Switch Engine Flag`, `Local/LAN Server`, `Toggle Online Docs`, & `System Specs`. |
| [agentCommands.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/agentCommands.ts) | `Run Browser Agent`, `Run Coding Agent`, & `View Browser Recordings`. |
| [accuracyCommands.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/accuracyCommands.ts) | `Rate Answer`, `Correct Answer`, `Confirm Pending Knowledge`, `Run Evaluation`, `Accuracy Metrics`, `Learning Report`, & `Toggle Brain Mode`. |
| [editorCommands.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/commands/editorCommands.ts) | `Open Panel`, `Ask Question`, `Generate Snippet`, `Run Current File`, `Create Project`, `Start/Stop Server`, serta interaksi seleksi kode `Ctrl+L` (decoration, HoverProvider, QuickFix). |

## Alur Build & Bundling
- `npm run check-types` memverifikasi strict TypeScript (`tsc --noEmit`).
- `node esbuild.js --production` membundel seluruh `src/extension.ts` + `src/commands/*` + `axios` ke 1 berkas `dist/extension.js` sehingga `.vsix` hanya berisi 10 file (~126 KB) tanpa `node_modules/`.

