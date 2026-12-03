"""A tiny JavaScript-rendered demo shop used as the 'dynamic site' scraping target.

It is deliberately separate from the ``price_monitor`` package: it never imports it and could be
deployed on its own. Its HTML contains no product data - everything is fetched from ``/api``
after a deliberate delay and rendered client-side.
"""
