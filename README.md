# kindle-send

CLI tool to convert and send documents to your Kindle via Amazon's Send to Kindle service.

## Features

- Sends PDFs, EPUBs, DOCs, and other native Kindle formats directly
- Auto-converts unsupported formats (CBZ, DJVU, FB2, etc.) to EPUB via Calibre before sending
- OAuth authentication with Amazon's Send to Kindle API

## Usage

```bash
kindle-send document.pdf
kindle-send book.epub
kindle-send comic.cbz  # auto-converts via calibre
```

## Dependencies

- Python 3 + `stkclient`
- [Calibre](https://calibre-ebook.com/) (optional, for format conversion)
