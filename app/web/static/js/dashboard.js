/* Dashboard greeting, clock and interactive trend SVG chart */
(() => {
    const now = new Date();
    const h = now.getHours();
    const greet = document.getElementById("ov-greeting");
    if (greet) {
        greet.textContent = h < 12 ? "Good morning" : (h < 17 ? "Good afternoon" : "Good evening");
    }
    const today = document.getElementById("ov-today");
    if (today) {
        today.textContent = now.toLocaleDateString("en-IN", {
            weekday: "long",
            day: "numeric",
            month: "short",
            year: "numeric",
        });
    }

    const dataEl = document.getElementById("ov-trend-data");
    const valEl = document.getElementById("ov-trend-values");
    const svg = document.getElementById("ov-chart-svg");
    const tip = document.getElementById("ov-tip");
    const box = document.getElementById("ov-chart");
    if (!dataEl || !valEl || !svg || !tip || !box) return;

    const days = JSON.parse(dataEl.textContent || "[]");
    const values = JSON.parse(valEl.textContent || '{"quantity":[],"amount":[]}');
    let metric = "quantity";
    const NS = "http://www.w3.org/2000/svg";
    const nf1 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });
    const nf0 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

    const fmt = (v, m) => (m === "amount" ? "\u20b9" + nf0.format(v) : nf1.format(v) + " L");
    const label = (iso, long) => {
        const dt = new Date(iso + "T00:00:00");
        return dt.toLocaleDateString(
            "en-IN",
            long ? { weekday: "short", day: "numeric", month: "short" } : { day: "numeric", month: "short" }
        );
    };
    const el = (name, attrs) => {
        const node = document.createElementNS(NS, name);
        for (const k in attrs) node.setAttribute(k, attrs[k]);
        return node;
    };
    const niceMax = (v) => {
        if (v <= 0) return 1;
        const p = Math.pow(10, Math.floor(Math.log10(v)));
        const n = v / p;
        return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
    };

    const summary = (series) => {
        const total = series.reduce((a, b) => a + b, 0);
        const peak = series.indexOf(Math.max.apply(null, series));
        const totalEl = document.getElementById("ov-trend-total");
        const avgEl = document.getElementById("ov-trend-avg");
        const peakEl = document.getElementById("ov-trend-peak");
        if (totalEl) totalEl.textContent = fmt(total, metric);
        if (avgEl) avgEl.textContent = fmt(total / (series.length || 1), metric);
        if (peakEl) {
            peakEl.textContent = total > 0 && days[peak]
                ? label(days[peak]) + " \u00b7 " + fmt(series[peak], metric)
                : "\u2014";
        }
    };

    const draw = () => {
        const isDark = document.documentElement.getAttribute("data-theme") === "dark";
        const accent = isDark ? "#10b981" : "#4f6ef7";
        const axisBase = isDark ? "#383842" : "#cbd5e1";
        const axisGrid = isDark ? "#25252c" : "#eef2f7";
        const dotRing = isDark ? "#1b1b1f" : "#fff";
        const series = values[metric] || [];
        const W = box.clientWidth;
        const H = box.clientHeight;
        if (!W || !H || !series.length) {
            summary(series);
            return;
        }
        const m = { t: 12, r: 12, b: 26, l: 52 };
        const iw = W - m.l - m.r;
        const ih = H - m.t - m.b;
        const max = niceMax(Math.max.apply(null, series.concat([0])));
        const n = series.length;
        const x = (i) => m.l + (n === 1 ? iw / 2 : (i / (n - 1)) * iw);
        const y = (v) => m.t + ih - (v / max) * ih;

        svg.setAttribute("viewBox", "0 0 " + W + " " + H);
        while (svg.firstChild) svg.removeChild(svg.firstChild);

        const defs = el("defs", {});
        const grad = el("linearGradient", { id: "ov-area", x1: 0, y1: 0, x2: 0, y2: 1 });
        grad.appendChild(el("stop", { offset: "0%", "stop-color": accent, "stop-opacity": isDark ? "0.28" : "0.22" }));
        grad.appendChild(el("stop", { offset: "100%", "stop-color": accent, "stop-opacity": "0" }));
        defs.appendChild(grad);
        svg.appendChild(defs);

        const axis = el("g", { class: "axis" });
        for (let g = 0; g <= 4; g++) {
            const gv = (max * g) / 4;
            const gy = y(gv);
            axis.appendChild(el("line", {
                x1: m.l,
                x2: W - m.r,
                y1: gy,
                y2: gy,
                stroke: g === 0 ? axisBase : axisGrid,
                "stroke-width": 1,
            }));
            const t = el("text", { x: m.l - 8, y: gy + 4, "text-anchor": "end" });
            t.textContent = metric === "amount" ? "\u20b9" + nf0.format(gv) : nf0.format(gv);
            axis.appendChild(t);
        }
        const step = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(iw / 64))));
        for (let i = 0; i < n; i += step) {
            const xt = el("text", { x: x(i), y: H - 6, "text-anchor": "middle" });
            xt.textContent = label(days[i]);
            axis.appendChild(xt);
        }
        svg.appendChild(axis);

        const pts = series.map((v, i) => [x(i), y(v)]);
        const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
        svg.appendChild(el("path", {
            d: line + " L" + x(n - 1) + " " + y(0) + " L" + x(0) + " " + y(0) + " Z",
            fill: "url(#ov-area)",
        }));
        svg.appendChild(el("path", {
            d: line,
            fill: "none",
            stroke: accent,
            "stroke-width": 2,
            "stroke-linejoin": "round",
            "stroke-linecap": "round",
        }));

        const cross = el("line", {
            y1: m.t,
            y2: m.t + ih,
            stroke: "#94a3b8",
            "stroke-width": 1,
            "stroke-dasharray": "3 3",
            opacity: 0,
        });
        const dot = el("circle", { r: 5, fill: accent, stroke: dotRing, "stroke-width": 2, opacity: 0 });
        svg.appendChild(cross);
        svg.appendChild(dot);

        const hit = el("rect", { x: m.l - 10, y: 0, width: iw + 20, height: H, fill: "transparent" });
        svg.appendChild(hit);

        const show = (evt) => {
            const r = svg.getBoundingClientRect();
            const px = (evt.touches ? evt.touches[0].clientX : evt.clientX) - r.left;
            let idx = n === 1 ? 0 : Math.round(((px - m.l) / iw) * (n - 1));
            idx = Math.max(0, Math.min(n - 1, idx));
            const cx = x(idx);
            const cy = y(series[idx]);
            cross.setAttribute("x1", cx);
            cross.setAttribute("x2", cx);
            cross.setAttribute("opacity", 1);
            dot.setAttribute("cx", cx);
            dot.setAttribute("cy", cy);
            dot.setAttribute("opacity", 1);
            tip.innerHTML = label(days[idx], true)
                + "<br>Quantity <b>" + fmt(values.quantity[idx], "quantity") + "</b>"
                + "<br>Amount <b>" + fmt(values.amount[idx], "amount") + "</b>";
            tip.style.left = Math.min(Math.max(cx, 80), W - 80) + "px";
            tip.style.top = cy + "px";
            tip.style.opacity = 1;
        };
        const hide = () => {
            cross.setAttribute("opacity", 0);
            dot.setAttribute("opacity", 0);
            tip.style.opacity = 0;
        };
        hit.addEventListener("mousemove", show);
        hit.addEventListener("touchstart", show, { passive: true });
        hit.addEventListener("touchmove", show, { passive: true });
        hit.addEventListener("mouseleave", hide);

        summary(series);
    };

    document.querySelectorAll(".qt-dash-toggle button[data-metric]").forEach((btn) => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".qt-dash-toggle button[data-metric]").forEach((b) => {
                b.classList.remove("is-active");
                b.setAttribute("aria-selected", "false");
            });
            btn.classList.add("is-active");
            btn.setAttribute("aria-selected", "true");
            metric = btn.getAttribute("data-metric");
            draw();
        });
    });

    let pending;
    window.addEventListener("resize", () => {
        clearTimeout(pending);
        pending = setTimeout(draw, 120);
    });
    window.addEventListener("qt:themechange", draw);
    draw();
})();
