# Eksport giftboxy.pl z Shoper REST API

Eksport danych sklepu giftboxy.pl do migracji na Shopify, tylko do odczytu: skrypt wysyła wyłącznie żądania GET.

```bash
python3 eksport_shoper.py --test   # jedno zapytanie GET /products?limit=1
python3 eksport_shoper.py          # pełny eksport -> eksport/*.json, eksport/podsumowanie.csv, giftboxy_shoper_eksport.zip
```

**Token.** Najlepiej jako sekret sieciowy środowiska Claude Code („System_AI – Shoper giftboxy”): host `giftboxy.pl`, prefiks ścieżki `/webapi/rest/`, nagłówek `Authorization` z prefiksem `Bearer`. Lokalnie można go też podać w pliku `.env` (wzór w `.env.example`). Wyniki eksportu i `.env` są w `.gitignore`.

**Zasoby:** products, product-stocks, product-images, attributes, attribute-groups, categories, categories-tree, collections, producers, availabilities, units, taxes, aboutpages, news, news-categories, news-tags, redirects.
