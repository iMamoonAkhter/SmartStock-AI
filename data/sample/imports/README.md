# Demonstration import templates

These CSVs contain invented demonstration products, contacts and historical sales.
Barcodes are demonstration strings, not verified GTINs. Nothing is automatically
loaded. Review every row and confirm explicitly. Import the supplier template
first when retaining product supplier names, then explicitly approve missing
demo categories, and finally import historical sales with source_system=demo.
Use a separate demonstration store; never represent these rows as real sales.

CSV is UTF-8 (optional BOM), comma-delimited, with headers and normal CSV quoting.
In Excel format SKU, barcode, invoice and phone cells as Text before entering
values; numeric cells cannot recover leading zeros already discarded by Excel.
Historical sales never create receipts, batches or stock movements.
