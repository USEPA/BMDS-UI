// Escape user text before it enters plotly title/legend/hover test.
// Plotly parses a subset of HTML (<a>, <b>, <br>...) in these fields.
export const plotlyEscape = s =>
    String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
