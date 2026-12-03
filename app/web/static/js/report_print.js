/*
 * Print the report preview (#mcc-report-preview-content) as a clean document,
 * and size the preview dialog tightly to the rendered report table width.
 *
 * The preview is copied into a hidden iframe and printed there, so it runs as
 * normal page flow instead of an absolutely positioned box inside the modal.
 * Browsers ignore page breaks inside absolutely positioned content; here they
 * work, so every member of a ledger report (marked .rp-member-start in
 * report_preview.html) starts on its own page. The preview's own <style> tags
 * travel with it (e.g. landscape pages for wide reports).
 */
(function () {
    const FRAME_ID = "report-print-iframe";
    const CONTENT_ID = "mcc-report-preview-content";

    // Undo the in-page print trick (hidden page + absolute receipt): inside the iframe it is the whole page
    const RESET = `
        html, body { margin: 0; padding: 0; background: #fff; }
        body * { visibility: visible !important; }
        .thermal-receipt { position: static !important; padding: 0 !important; max-width: none !important; }
        .no-print { display: none !important; }
    `;

    function fitPreviewModalWidth() {
        const preview = document.getElementById(CONTENT_ID);
        if (!preview) return;
        const dialog = preview.closest("dialog.qt-modal--xl");
        if (!dialog) return;

        // While loading spinner is active or preview is empty, keep compact width
        if (!preview.querySelector(".thermal-receipt")) {
            dialog.style.setProperty("--qt-preview-w", "min(480px, calc(100vw - 32px))");
            return;
        }

        // Measure intrinsic width of every report table after temporarily clearing
        // percentage <col> widths so Blink does not inflate narrow columns (e.g. cell / 0.08).
        let contentWidth = 0;
        preview.querySelectorAll("table").forEach((table) => {
            const isRp = table.classList.contains("rp-table");
            const cols = Array.from(table.querySelectorAll("colgroup col"));
            const prevColWidths = cols.map((col) => col.style.width);
            const prevLayout = table.style.tableLayout;
            const prevWidth = table.style.width;
            const prevMin = table.style.minWidth;
            const cells = table.querySelectorAll("th, td");
            const prevWrap = [];

            if (isRp) {
                cols.forEach((col) => { col.style.width = ""; });
                table.style.tableLayout = "auto";
                table.style.width = "auto";
                table.style.minWidth = "0";
                cells.forEach((c, idx) => {
                    prevWrap[idx] = c.style.whiteSpace;
                    c.style.whiteSpace = "nowrap";
                });
            }

            const measured = table.getBoundingClientRect().width || table.scrollWidth;
            const extra = table.classList.contains("rp-table--fixed") ? 40 : 8;
            contentWidth = Math.max(contentWidth, measured + extra);

            if (isRp) {
                cells.forEach((c, idx) => { c.style.whiteSpace = prevWrap[idx]; });
                cols.forEach((col, idx) => { col.style.width = prevColWidths[idx]; });
                table.style.tableLayout = prevLayout;
                table.style.width = prevWidth;
                table.style.minWidth = prevMin;
            }
        });

        // Outer chrome padding: preview-body (40) + .thermal-receipt (48) + border/scrollbar cushion (16)
        const targetWidth = Math.max(460, Math.ceil(contentWidth + 104));
        const clamped = Math.min(targetWidth, Math.max(320, window.innerWidth - 32));
        dialog.style.setProperty("--qt-preview-w", `${clamped}px`);
    }

    document.addEventListener("htmx:afterSwap", (event) => {
        if (event.target && event.target.id === CONTENT_ID) {
            fitPreviewModalWidth();
            requestAnimationFrame(fitPreviewModalWidth);
        }
    });
    window.fitReportPreviewWidth = fitPreviewModalWidth;

    function frame() {
        let iframe = document.getElementById(FRAME_ID);
        if (!iframe) {
            iframe = document.createElement("iframe");
            iframe.id = FRAME_ID;
            iframe.title = "Report print";
            iframe.setAttribute("aria-hidden", "true");
            Object.assign(iframe.style, { position: "fixed", right: "0", bottom: "0", width: "0", height: "0", border: "0" });
            document.body.appendChild(iframe);
        }
        return iframe;
    }

    window.printReportPreview = function () {
        const preview = document.getElementById(CONTENT_ID);
        if (!preview || !preview.innerHTML.trim()) {
            window.print();
            return;
        }
        const iframe = frame();
        const doc = iframe.contentWindow.document;
        doc.open();
        doc.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>${document.title}</title></head>`
            + `<body>${preview.innerHTML}<style>${RESET}</style></body></html>`);
        doc.close();
        // Let the copied content lay out before printing
        setTimeout(() => {
            try {
                iframe.contentWindow.focus();
                iframe.contentWindow.print();
            } catch (err) {
                console.error("Report print in a frame failed; printing the page instead", err);
                window.print();
            }
        }, 250);
    };
})();
