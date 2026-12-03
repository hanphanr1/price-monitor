// Renders the product price-history chart from JSON embedded in the page.
(function () {
  "use strict";
  const el = document.getElementById("chart-data");
  const canvas = document.getElementById("price-chart");
  if (!el || !canvas || !window.Chart) return;
  const data = JSON.parse(el.textContent);
  const fmt = new Intl.NumberFormat("en-US", { style: "currency", currency: data.currency || "USD" });
  const ctx = canvas.getContext("2d");
  const gradient = ctx.createLinearGradient(0, 0, 0, 320);
  gradient.addColorStop(0, "rgba(79, 70, 229, 0.28)");
  gradient.addColorStop(1, "rgba(79, 70, 229, 0.0)");

  new Chart(ctx, {
    type: "line",
    data: {
      labels: data.labels,
      datasets: [{
        label: "Price",
        data: data.prices,
        borderColor: "#4f46e5",
        backgroundColor: gradient,
        fill: true,
        tension: 0.25,
        borderWidth: 2.5,
        pointRadius: data.prices.length > 40 ? 0 : 3,
        pointHoverRadius: 5,
        pointBackgroundColor: "#4f46e5",
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => " " + fmt.format(c.parsed.y) } },
      },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 8, color: "#64748b" } },
        y: {
          grid: { color: "#eef0f5" },
          ticks: { color: "#64748b", callback: (v) => fmt.format(v) },
          grace: "8%",
        },
      },
    },
  });
})();
