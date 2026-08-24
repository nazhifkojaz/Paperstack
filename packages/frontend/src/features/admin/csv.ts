/** CSV export for the console's tables. Nulls become empty cells —
 *  spreadsheets read that as blank, which is "not reported", not 0. */

export type CsvRecord = Record<string, string | number | null>;

/** RFC-4180-ish escaping: quote fields containing a comma, quote, or newline. */
function escape(field: string): string {
    return /[",\n\r]/.test(field) ? `"${field.replace(/"/g, '""')}"` : field;
}

/** Serialize records to CSV. Column order is the first record's key order. */
export function toCsv(records: CsvRecord[]): string {
    if (records.length === 0) return '';
    const headers = Object.keys(records[0]);
    const lines = [headers.join(',')];
    for (const record of records) {
        lines.push(
            headers
                .map((h) => escape(record[h] == null ? '' : String(record[h])))
                .join(','),
        );
    }
    return `${lines.join('\n')}\n`;
}

/** Build a CSV blob and trigger a download of it. */
export function downloadCsv(filename: string, records: CsvRecord[]): void {
    const blob = new Blob([toCsv(records)], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename.endsWith('.csv') ? filename : `${filename}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
}
