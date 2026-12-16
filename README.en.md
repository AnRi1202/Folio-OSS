# Folio

[日本語](README.md) · **English** · [User guide](docs/guide.en.md)

Folio is a personal library for research papers that runs on your computer. Search the full text of your PDFs, read highlighted passages alongside your comments, and follow references between papers on a citation map. **You can do all of this without setting up AI.**

[Quick start](#quick-start) · [Read your first paper](#read-your-first-paper) · [Explore citations](#explore-citations) · [AI and external services](#ai-and-external-services)

![Search for “array”, open a paper, select a sentence, and save a comment with the highlight](docs/images/reading.gif)

*The interface is in Japanese. Both demos have English and Japanese captions and use fictional papers. [View a still image of the reader](docs/images/reader.png).*

## Quick start

On Linux, install Git, Python 3 with `venv`, and a browser. We tested Folio with Python 3.12 and Chrome.

```bash
git clone https://github.com/AnRi1202/Folio-OSS.git
cd Folio-OSS
./install.sh
./start.sh --open
```

`install.sh` creates a virtual environment, installs dependencies, and runs the tests. After the first setup, run just `./start.sh --open`.

If the browser stays closed, copy the entire URL after `Folio:` in the terminal and open it in your browser. **The URL contains a sign-in token. Keep it out of screenshots and shared messages.** Press Ctrl+C in the terminal to stop Folio.

> [!IMPORTANT]
> Folio stores PDFs and annotations on your device. Adding a paper may send its DOI or title to external services. Folio can still look up papers that cite it when automatic metadata lookup is off. Only import material you can share externally. [See what Folio sends and where](docs/guide.en.md#storage-and-external-services).

## Read your first paper

1. Click **Add PDF (PDFを追加)** at the top left and choose a file, or drag a PDF onto the drop zone (PDFをドロップして追加).
2. Click a row to see the paper’s details on the right. **Double-click the row** to open the PDF in a new tab.
3. Drag across a passage and pick a highlight color. To attach a comment, choose **Add comment (メモ)**, type your note, then click **Save comment (メモを保存)**.
4. In **Annotations (注釈)** on the right, click a page number to return to the passage. Click **Annotated PDF (注釈付きPDF)** to export a copy.

<img src="docs/images/memo.png" alt="A selected passage with five highlight colors, a comment box, and a save button" width="400">

### If you have a DOI or URL

Click **DOI / arXiv / URL** at the top left and enter the identifier or link. If Folio adds only a bibliographic record, go to **Info (情報)** on the right and choose **Attach PDF (PDFを添付)**.

For IEEE Xplore and ACM Digital Library links, including DOIs starting with `10.1109/` or `10.1145/`, Folio opens a manual import dialog. Click **Open publisher page (出版社のページを開く)**. Save the PDF in accordance with the publisher’s terms, then select the file or drop it into the dialog.

<details>
<summary>Show the manual import dialog for IEEE and ACM</summary>

<img src="docs/images/manual.png" alt="A link to the publisher and a button for choosing a PDF on your device" width="460">

</details>

## Find a paper

Search by title, author, tag, or full text in the top search bar. Click a subject or tag on the left to filter the list. Click it again to clear the filter. In this example, the right panel is closed and the citation count and date added are hidden under List columns (一覧の表示列) in settings.

![A library of 14 example papers with subjects and tags on the left and each paper’s title, authors, year, and venue in the table](docs/images/library.png)

Select papers and click **BibTeX** to export their citations. With nothing selected, Folio exports the current list.

## Explore citations

Open **Citation map (引用マップ)** on the left. Change the layout from chronological order (年代順) to **Network (ネットワーク)**. Click a paper, then choose **Show neighbors only (周辺だけ表示)** to isolate its direct connections.

![Switch to the network view, select a paper, and narrow the map from 14 papers to that paper and its five neighbors](docs/images/mapping.gif)

[View a still image of the full network](docs/images/citation-map.png)

- **Arrows** point from a paper to the work it cites. A dot’s size reflects how often other papers in your library cite it. Its color indicates publication year.
- **Click a dot** to see references and citing papers on the right. Double-click to open the paper.
- Folio estimates links by matching references to records in your library. If you have only one paper or see no connections, enable **Show isolated papers (孤立した論文も表示)**.

## AI and external services

Choose a provider in the AI tab on the right. Select a passage and press Ctrl+L or ⌘L to include it in your question. Check the provider and the terms covering your materials before sending them. Access to a paper may come with restrictions on AI summarization or translation.

[Provider setup, web search, and data sharing](docs/guide.en.md) · [Keyboard shortcuts, OCR, and background service](docs/guide.en.md#keyboard-shortcuts)

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

## License

Folio’s code is available under the [MIT License](LICENSE). It uses [KaTeX 0.16.22](static/KATEX-LICENSE.txt) for math and public domain map outlines from [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/). Rights to imported papers and images remain with their respective owners.
