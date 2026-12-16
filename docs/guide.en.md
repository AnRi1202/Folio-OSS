# Folio user guide

[日本語](guide.md) · **English** · [Back to README](../README.en.md)

## Storage and external services

When started normally, Folio listens on `127.0.0.1` and stores PDFs, bibliographic records, annotations, vocabulary, and chat history in `~/.local/share/folio/` by default. Set `PDF_WORKBENCH_DATA` at startup to change the storage location. To make a backup, stop Folio and copy the entire data directory.

| Action | Where data goes |
|---|---|
| Read, highlight, or take notes on PDFs, or view the citation map | These features use your local library. The citation map estimates citation links between papers in your library. |
| Automatically look up PDF metadata | Folio sends DOIs to Crossref and arXiv IDs to arXiv. If Folio cannot identify the title, it may send possible titles or up to the first three lines of the PDF to OpenAlex. |
| Add a paper or use Related (「関連」) | Folio uses OpenAlex to look up later papers that cite the paper. It may send the DOI or title **even when automatic metadata lookup is off**. |
| Check publication venue and affiliations (「出版・所属を確認」) | Folio searches OpenAlex by title. After reviewing the results, select Save venue and citation count to the list (「掲載先と被引用数を一覧に保存」) to update the list. |
| Web Search (「Web検索」) | Folio sends search terms to DuckDuckGo. Web Search in the right panel works without AI. |
| AI chat | Folio sends your question, conversation, relevant document text or selection, and any pasted images to the provider you select. If you enable library search, Folio may also send excerpts from other papers. |
| Voice input | Supported browsers recognize speech on your device. If Folio uses your browser provider's speech recognition service, it prompts you for confirmation the first time. |

Some terms of use restrict AI summarization, AI translation, or sending PDFs to external services, even when you obtained the files legitimately. Check the terms set by your institution and the publisher. Only import materials you are allowed to share externally.

## Reading PDFs

- **Highlights and comments** — Select text and click Add comment (「メモ」). Choose a color, enter your comment, and click Save comment (「メモを保存」). The Annotations tab (「注釈」) on the right lists your selections and comments.
- **Notes for the whole paper** — Folio automatically saves what you write in the Notes tab (「ノート」) on the right. When you finish reading, click Mark as read (「読み終えた」) at the top.
- **Figures, tables, and references** — Hover over an in-text link to preview the corresponding figure, table, or reference. After following a link to a figure or table, use your browser's Back button (「戻る」) to return to where you were reading.
- **Vocabulary** — Select a word or phrase and click Save word (「単語保存」). Review your saved terms in Vocabulary (「単語帳」) on the left.
- **Layout** — Use the button at the top left to toggle the subject list and the button at the top right to toggle the right panel. If you cannot see a tab, scroll the tab bar sideways or check Right sidebar tabs (「右サイドバーのタブ」) in settings.

## Keyboard shortcuts

| Action | Windows and Linux | macOS |
|---|---|---|
| Find text in the PDF | Ctrl+F | ⌘F |
| Go to the next match | Ctrl+G | ⌘G |
| Go to the previous match | Ctrl+Shift+G | ⌘Shift+G |
| Fit the PDF to the available width | Ctrl+0 | ⌘0 |
| Attach the selected text to an AI question | Ctrl+L | ⌘L |
| Save a comment | Ctrl+Enter | ⌘Enter |
| Insert a line break in the AI question field | Shift+Enter | Shift+Enter |

To zoom in or out of the PDF, hold Ctrl or ⌘ while scrolling. You can also click 「?」 in the top-right corner for help.

## Using AI

1. Set up the AI provider you want to use and start Folio.
2. Open the AI tab (「AI」) on the right and select a provider below the question field. In settings, check which providers you have allowed under Send to AI (「AI への送信」).
3. Open a PDF and select some text, then use Ask about this selection (「その場で質問」). You can also type a question in the chat on the right. Automatic Web Search (「Web検索（自動）」) is on by default. Turn it off to keep search terms from being sent to DuckDuckGo. Web searches from Ask about this selection use Claude Code's WebSearch.

### OpenAI-compatible API

This example assumes an OpenAI-compatible server is already running on port 8000 on the same device. Replace `your-model` with a model name provided by the server. Folio appends `/chat/completions` to the URL.

```bash
PDF_AI_URL=http://127.0.0.1:8000/v1 PDF_AI_MODEL=your-model ./start.sh --open
```

If the server requires authentication, set the `PDF_AI_KEY` environment variable. Keep the actual key out of your repository and any logs you share. When you select Local AI (「ローカル AI」), Folio sends requests to the URL you configured.

### Codex, Claude Code, and Cursor Agent

Install each CLI separately and sign in with your own account. Folio copies your CLI authentication files into a temporary directory when it runs the CLI. Check the terms of use, data handling practices, and billing settings before using it.

Translate full text (「全文翻訳」) runs in a new conversation tab and translates one page at a time. You can paste up to four screenshots into the question field per message. Cursor Agent does not support images. Folio records only the number of images in the chat history.

## OCR and running Folio in the background

If you cannot select text in a scanned PDF, choose Tools (「ツール」) → OCR current page (「現在のページをOCR」) to recognize the text. This requires Tesseract and the English and Japanese language data.

```bash
# Ubuntu / Debian
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn
```

To run Folio as a systemd user service on Linux, first stop any Folio instance you started manually.

```bash
./service.sh install
./service.sh url
```

The output of `./service.sh url` is for signing in. Keep it private. Use `./service.sh status` to check the service and `./service.sh stop` to stop it.

## Filling in missing publication metadata

You can provide an OpenAlex API key through `PDF_WORKBENCH_OPENALEX_KEY` or in `~/.config/folio/openalex.key`. Run `.venv/bin/python enrich-publication.py` to check publication venues, citation counts, and author affiliations across your library. By default, the command queries the external service and generates a report. With `--apply`, it creates a backup and saves the missing information.
