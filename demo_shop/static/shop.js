// Client-side rendering for the demo shop. The server HTML never contains products or prices.
(function () {
  "use strict";
  const params = new URLSearchParams(window.location.search);
  const at = params.get("at"); // optional time-travel timestamp, forwarded to the API
  const PER_PAGE = 8;

  const fmt = (amount, currency) =>
    new Intl.NumberFormat("en-US", { style: "currency", currency }).format(Number(amount));

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);

  function apiUrl(path, extra) {
    const q = new URLSearchParams(extra || {});
    if (at) q.set("at", at);
    const qs = q.toString();
    return path + (qs ? "?" + qs : "");
  }

  function productLink(sku) {
    return "/product/" + encodeURIComponent(sku) + (at ? "?at=" + encodeURIComponent(at) : "");
  }

  function card(p) {
    const sale = p.on_sale
      ? `<s class="was-price">${fmt(p.regular_price, p.currency)}</s><span class="badge-sale">-${p.discount_pct}%</span>`
      : "";
    return `
      <article class="product-card" data-sku="${esc(p.sku)}">
        <a href="${productLink(p.sku)}"><img src="${esc(p.image)}" alt="${esc(p.title)}" loading="lazy"></a>
        <div class="body">
          <span class="category">${esc(p.category)}</span>
          <h2 class="product-title"><a href="${productLink(p.sku)}">${esc(p.title)}</a></h2>
          <div class="price-row">
            <span class="price" data-price="${esc(p.price)}" data-currency="${esc(p.currency)}">${fmt(p.price, p.currency)}</span>
            ${sale}
          </div>
          <span class="stock ${p.in_stock ? "in" : "out"}">${p.in_stock ? "In stock" : "Out of stock"}</span>
        </div>
      </article>`;
  }

  async function getJSON(url) {
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error("HTTP " + res.status);
    return res.json();
  }

  // ---------------------------------------------------------------- listing page
  async function initListing() {
    const grid = document.getElementById("product-grid");
    const more = document.getElementById("load-more");
    const loading = document.getElementById("loading");
    const filter = document.getElementById("category-filter");
    let page = 0;
    let category = "";

    async function load(reset) {
      if (reset) { page = 0; grid.innerHTML = ""; }
      grid.dataset.loading = "true";
      loading.hidden = false;
      more.hidden = true;
      try {
        const data = await getJSON(apiUrl("/api/products", {
          page: page + 1, per_page: PER_PAGE, ...(category ? { category } : {}),
        }));
        page = data.page;
        grid.insertAdjacentHTML("beforeend", data.items.map(card).join(""));
        more.hidden = !data.has_more;
        grid.dataset.total = data.total;
      } catch (err) {
        grid.insertAdjacentHTML("beforeend", `<p class="error">Failed to load products: ${esc(err.message)}</p>`);
      } finally {
        loading.hidden = true;
        grid.dataset.loading = "false";
      }
    }

    more.addEventListener("click", () => load(false));
    filter.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-category]");
      if (!btn) return;
      filter.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === btn));
      category = btn.dataset.category;
      load(true);
    });

    getJSON("/api/categories").then((cats) => {
      filter.insertAdjacentHTML("beforeend", cats.map(
        (c) => `<button class="chip" data-category="${esc(c)}">${esc(c)}</button>`).join(""));
    }).catch(() => {});
    await load(true);
  }

  // ---------------------------------------------------------------- product page
  async function initDetail() {
    const box = document.getElementById("product-detail");
    const sku = decodeURIComponent(window.location.pathname.split("/").pop());
    try {
      const p = await getJSON(apiUrl("/api/products/" + encodeURIComponent(sku)));
      document.title = p.title + " - Gadget Outlet";
      box.innerHTML = `
        <img src="${esc(p.image)}" alt="${esc(p.title)}">
        <div>
          <span class="category">${esc(p.category)}</span>
          <h1 class="product-title" data-sku="${esc(p.sku)}">${esc(p.title)}</h1>
          <p>${esc(p.description)}</p>
          <div class="price-row big">
            <span class="price" data-price="${esc(p.price)}" data-currency="${esc(p.currency)}">${fmt(p.price, p.currency)}</span>
            ${p.on_sale ? `<s class="was-price">${fmt(p.regular_price, p.currency)}</s><span class="badge-sale">-${p.discount_pct}%</span>` : ""}
          </div>
          <span class="stock ${p.in_stock ? "in" : "out"}">${p.in_stock ? "In stock" : "Out of stock"}</span>
          <p><a href="/">&larr; Back to all products</a></p>
        </div>`;
    } catch (err) {
      box.innerHTML = `<p class="error">Could not load product: ${esc(err.message)}</p>`;
    } finally {
      box.dataset.loading = "false";
    }
  }

  if (document.getElementById("product-grid")) initListing();
  else if (document.getElementById("product-detail")) initDetail();
})();
