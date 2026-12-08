# INAPROC MCP: connection guide

A remote MCP server that answers read-only SQL over INAPROC procurement data for 2022-2027: RUP, realisasi, Jev scores and package details. It runs on Cloudflare Workers and queries R2 through Basin SQL, so you don't need to download anything.

Setup and refresh: [setup.md](setup.md). Architecture: [architecture.md](architecture.md). Doc index: [README.md](README.md).

- **URL:** `https://inaproc-mcp.pwguler.workers.dev/mcp` (streamable HTTP)
- **Auth:** `Authorization: Bearer <TOKEN>`. Requests without the token get HTTP 401.
- **Token:** not in this repo. It lives in a git-ignored `token` file at the repo root (chmod 600) and in the Worker secret `MCP_TOKEN`. Ask whoever operates the deployment for it.

Source data is from [data.inaproc.id](https://data.inaproc.id): **RUP** (Rencana Umum Pengadaan) is the planned procurement, **realisasi** is what was actually procured (tender and e-katalog), and **realisasi-RUP** links realized packages back to their `kode_rup`.

## Add it to a client

### Claude Code
```bash
claude mcp add --transport http --scope user inaproc https://inaproc-mcp.pwguler.workers.dev/mcp \
  --header "Authorization: Bearer <TOKEN>"
```

### Cursor
Edit `~/.cursor/mcp.json` (on Windows: `%USERPROFILE%\.cursor\mcp.json`):
```json
{
  "mcpServers": {
    "inaproc": {
      "url": "https://inaproc-mcp.pwguler.workers.dev/mcp",
      "headers": { "Authorization": "Bearer <TOKEN>" }
    }
  }
}
```

### Codex CLI
Edit `~/.codex/config.toml`:
```toml
[mcp_servers.inaproc]
url = "https://inaproc-mcp.pwguler.workers.dev/mcp"
bearer_token_env_var = "INAPROC_MCP_TOKEN"
```
Then run `export INAPROC_MCP_TOKEN=<TOKEN>`.

### pi
```bash
pi mcp add inaproc --url https://inaproc-mcp.pwguler.workers.dev/mcp --bearer-token-env-var INAPROC_MCP_TOKEN
export INAPROC_MCP_TOKEN=<TOKEN>
```

### Plain curl (quick test)
```bash
curl -s https://inaproc-mcp.pwguler.workers.dev/mcp \
  -H "Authorization: Bearer <TOKEN>" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"list_tables","arguments":{}}}'
```

## Tools

| Tool | Arguments | What it does |
|---|---|---|
| `list_tables` | none | Lists every table |
| `describe_table` | `table` | Shows a table's columns and types |
| `query_sql` | `sql` | Runs one read-only query (SELECT, WITH, SHOW, DESCRIBE or EXPLAIN). LIMIT is at most 10,000 in Basin SQL, and the Worker returns at most 5,000 rows (`truncated: true` when cut). |

## Data overview

All 12 tables live in namespace `inaproc`. Raw tables and `packages` are partitioned by `tahun` (INT, 2022-2027). 2027 is still a thin early file, not a full year.

Values are rupiah. **Never add RUP values (plans) to realisasi values (spend).** They measure different things. Show them side by side.

### Raw tables (the crawl)

| Table | What it is | Grain | Key |
|---|---|---|---|
| `rup` | RUP Anggaran (the site's default "paket" plan view). One planned package, value in `total_nilai`. | One row per planned package in that year's Anggaran export. In 2022-2023 a `kode_rup` can appear twice for unrelated packages (see [Gotchas](#gotchas)). | `kode_rup` |
| `rup_kegiatan` | RUP Kegiatan, an alternate view of the same plans. Same columns as `rup`, slightly more rows: the extras are packages that appear only in Kegiatan. | One row per planned package in the Kegiatan export. | `kode_rup` |
| `realisasi` | Executed procurement: tender, e-katalog, non-tender, pencatatan, toko daring, and similar sources. | One row per transaction line. For E-Katalog 5.0 that is often one item of an order, not the whole order. | `kode_paket` + `sumber_transaksi` |
| `realisasi_rup` | Plan-versus-actual, one row per RUP. `nilai_pagu_perencanaan` is the planned pagu; `nilai_realisasi` is the realized amount. `status_rup` is `RUP Terealisasikan` or `RUP Belum Terealisasikan`. | One row per `kode_rup` per year (2027 has 8 rows that are not in `rup`). | `kode_rup`, and `kode_realisasi` when realized |

Row counts:

| Table | 2022 | 2023 | 2024 | 2025 | 2026 | 2027 | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| `rup` | 4,521,892 | 5,641,460 | 5,860,156 | 5,418,586 | 4,808,732 | 4,169 | 26,254,995 |
| `rup_kegiatan` | 4,551,191 | 5,663,823 | 5,866,998 | 5,422,781 | 4,811,043 | 91 | 26,315,927 |
| `realisasi` | 2,074,443 | 7,547,844 | 11,131,193 | 4,913,825 | 2,812,441 | 63 | 28,479,809 |
| `realisasi_rup` | 4,521,892 | 5,641,460 | 5,860,156 | 5,418,586 | 4,808,732 | 4,177 | 26,255,003 |

Market size (`sum(total_nilai)`, trillion rupiah). These are not additive across the two sources:

| Source | 2022 | 2023 | 2024 | 2025 | 2026 | 2027 |
|---|---:|---:|---:|---:|---:|---:|
| RUP plans (`rup.total_nilai`) | 1,010.15 | 1,201.54 | 1,253.29 | 1,198.05 | 1,147.84 | 8.55 |
| Realisasi spend (`realisasi.total_nilai`) | 478.05 | 649.50 | 604.92 | 741.43 | 516.17 | 0.22 |

Kegiatan-only packages (in `rup_kegiatan` but not in `rup` of the same year): 27,157 (2022), 22,363 (2023), 6,842 (2024), 4,195 (2025), 2,311 (2026), 0 (2027). `packages` with `rup_view = 'kegiatan'` (6,642 rows) are drawn from this set.

### `packages` (Jev scores)

One row per **filtered** package. The filter drops `jenis_pengadaan` containing Konstruksi, `metode_pengadaan` Dikecualikan, realisasi Swakelola, and RUP that is not `cara_pengadaan = Penyedia`, then applies a non-tech keyword list with a tech-name override. Jev then assigns a category and a 0-100 relevance score for fit with Intiva, Intek and eBdesk. The same prompt (`v2`) and model (`typesafe/jev-1.14`) were used for every batch, and relevance is stored as `round(jev_score * 25)` (integer 0-100). No scale conversion is needed between batches.

`score_batch` says which threshold the row came from:

| score_batch | What it is | Value floor | Years | Rows |
|---|---|---|---|---:|
| `full_500jt` | Original Jev run: RUP and realisasi, K/L and pemda. | ≥ Rp 500 juta | 2022-2027 | 645,767 |
| `pemda_100jt` | Later pemda list run: RUP only, every provinsi, kabupaten and kota, not already in `full_500jt`. | Rp 100 juta up to (but not including) Rp 500 juta | 2023-2027 | 692,610 |
| `kl_100jt` | Later K/L list run: RUP only, central K/L except Polri, Kejaksaan, Kemhan (incl. TNI) and BIN, not already in `full_500jt` or `pemda_100jt`. | Rp 100 juta up to (but not including) Rp 500 juta | 2023-2027 | 272,532 |

75 packages appeared in both the pemda and K/L candidate lists (pemda coding/AI-learning packages that the K/L list also kept). They are tagged `pemda_100jt`. Realisasi was not extended below Rp 500 juta, and 2022 has no 100 juta batch. Filter `score_batch = 'full_500jt'` (or `value >= 500000000`) to recover the original set.

- `source = 'rup'`: `kode` is the `kode_rup`. 1,320,702 rows, of which 1,314,060 come from Anggaran and 6,642 from Kegiatan-only.
- `source = 'realisasi'`: `kode` is the `kode_paket` and `sumber` is the `sumber_transaksi`. 290,207 rows, all in `full_500jt`. 20,958 of these are `unit = 'item'`: E-Katalog 5.0 orders that were split so only the relevant item names are counted.

| source | 2022 | 2023 | 2024 | 2025 | 2026 | 2027 | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| realisasi | 40,268 | 60,998 | 84,049 | 67,829 | 37,046 | 17 | 290,207 |
| rup | 55,420 | 311,813 | 348,925 | 319,461 | 283,782 | 1,301 | 1,320,702 |
| all | 95,688 | 372,811 | 432,974 | 387,290 | 320,828 | 1,318 | 1,610,909 |

### Package details

Details were first fetched for every package with **relevance ≥ 75** in the ≥ Rp 500 juta set, plus a seeded random sample of about 2,000 packages per year per kind (all of 2027). A later list-building pass added more RUP details for selected K/L and pemda packages, including some in the Rp 100-500 juta band, but the new 100-500 juta rows are not fully covered. Join on `kode_paket` / `kode_rup` and filter with `packages` when you want only the high-relevance set. The random sample is dominated by ordinary construction and goods, so do not treat a details table on its own as a tech-market sample.

Routing follows the source site: `sumber` containing "tender" has tender detail + jadwal; E-Katalog Versi 6.0 has ekatalog item/order/RUP pages; E-Katalog 5.0, Pencatatan, Toko Daring, Non Tender and similar sources have **no detail page**.

| Table | What it is | Grain | Key |
|---|---|---|---|
| `packagedetails_rup` | RUP detail panel: specification, pagu, selection and contract schedule (month precision, Indonesian month names). | One row per `kode_rup` (3,243 unique). | `kode_rup` |
| `packagedetails_rup_sumber_dana` | Funding lines of that RUP, with pagu per MAK. | One row per funding line (4,189 rows, 2,919 distinct `kode_rup`). | `kode_rup` |
| `packagedetails_tender` | Tender header: HPS, pagu, evaluation method, qualification, dates. | One row per `kode_paket` (10,336). | `kode_paket` |
| `packagedetails_tender_jadwal` | Tender stages through "Penandatanganan Kontrak", with English datetimes. | One row per stage (141,659 rows, 10,336 packages, about 14 stages each). | `kode_paket` + `urutan` |
| `packagedetails_ekatalog_barang` | Items on an E-Katalog 6.0 order: product, qty, unit price, subtotal. | One row per item (21,654 rows, 4,740 packages). No 2022-2023 (v6 starts in 2024). | `kode_paket` |
| `packagedetails_ekatalog_pesanan` | The order header (satker, location JSON, metode). | One row per order (4,740). | `kode_paket` |
| `packagedetails_ekatalog_rup` | Link from the order to one or more RUP lines, billed amount, payment term. | One row per RUP line of an order (5,075 rows, 4,740 packages). | `kode_paket` + `kode_rup` + `termin` |

| Table | 2022 | 2023 | 2024 | 2025 | 2026 | 2027 | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| `packagedetails_rup` | 539 | 635 | 868 | 639 | 549 | 13 | 3,243 |
| `packagedetails_rup_sumber_dana` | 715 | 773 | 1,071 | 844 | 773 | 13 | 4,189 |
| `packagedetails_tender` | 2,114 | 2,059 | 2,047 | 2,034 | 2,042 | 40 | 10,336 |
| `packagedetails_tender_jadwal` | 27,910 | 27,376 | 27,863 | 28,407 | 29,372 | 731 | 141,659 |
| `packagedetails_ekatalog_barang` | — | — | 462 | 10,524 | 10,633 | 35 | 21,654 |
| `packagedetails_ekatalog_pesanan` | — | — | 160 | 2,269 | 2,297 | 14 | 4,740 |
| `packagedetails_ekatalog_rup` | — | — | 162 | 2,347 | 2,552 | 14 | 5,075 |

## Column dictionary

Types and examples are from live `DESCRIBE` and `SELECT` calls, not guesses. Columns whose meaning is not fully confirmed are marked **inferred**.

### `rup` and `rup_kegiatan` (same columns)

| Column | Type | Meaning | Example |
|---|---|---|---|
| `kode_rup` | TEXT | RUP package id. | `60262485` |
| `tahun` | INT | Partition year (the crawl file's year). | `2025` |
| `tahun_anggaran` | TEXT | Budget year as crawled. Matches `tahun` in the files loaded today. | `2025` |
| `nama_instansi` | TEXT | Buying agency / KLPD. | `KAB. JEPARA` |
| `satker` | TEXT | Working unit. Use this: `coalesce(nama_satuan_kerja, nama_satker)`. Both source columns are also kept because the crawl mixed the two names. | `SEKRETARIAT DAERAH - 4.01.0.00.0.00.01.0000` |
| `nama_paket` | TEXT | Package name. | `Belanja Jasa Outsourching di Ruang Lingkup SETDA` |
| `total_nilai` | DOUBLE | Planned package value, rupiah. | `523890000` |
| `cara_pengadaan` | TEXT | `Penyedia` (18.9M) or `Swakelola` (7.4M). | `Penyedia` |
| `metode_pengadaan` | TEXT | Selection method. 2025 values include Pengadaan Langsung, E-Purchasing, `-`, Dikecualikan, Penunjukan Langsung, Tender, Seleksi, Tender Cepat, and a few others. | `E-Purchasing` |
| `jenis_pengadaan` | TEXT | 2025: Barang, `-`, Jasa Lainnya, Pekerjaan Konstruksi, Jasa Konsultansi, Terintegrasi. | `Jasa Lainnya` |
| `sumber_dana` | TEXT | Funding source. Multiple sources are joined with `;` (for example `APBD;APBDP`). See [Gotchas](#gotchas) before filtering on `;`. | `APBDP` |
| `produk_dalam_negeri` | TEXT | Domestic-product flag: `Ya` / `Tidak` / `-`. **Inferred** as the PDN preference. | `Ya` |
| `status_umk` | TEXT | `Ya` / `Tidak`. **Inferred** as the micro/small-enterprise (UMK) preference. | `Ya` |
| `cara_pengadaan_label` | TEXT | 2027 only (`Pengadaan Penyedia` / `Pengadaan Swakelola`). Null in 2022-2026. | `Pengadaan Penyedia` |

### `realisasi`

| Column | Type | Meaning | Example |
|---|---|---|---|
| `kode_paket` | TEXT | Package / order id. Unique only together with `sumber_transaksi`. Tender and non-tender ids look like `10223119000`; E-Katalog 6.0 ids look like `01JWR2YCM8C26J7G384P66MAXK`. | `01JWR2YCM8C26J7G384P66MAXK` |
| `kode_rup` | TEXT | Linked RUP id, or several ids separated by `;` (17,897 such rows in 2025), or empty (297,756 in 2025). | `59880701;59880782;59880960` |
| `sumber_transaksi` | TEXT | Channel: E-Katalog Versi 5.0 / 6.0, Tender, Non Tender, Pencatatan Non Tender, Pencatatan Swakelola, Toko Daring, Simpel Pencatatan, E-Order DKI Jaya, plus a few "Versi 5" labels in 2026. | `E-Katalog Versi 6.0` |
| `nama_penyedia` | TEXT | Vendor / supplier. Sometimes `-`. | `GRACELINA UTAMA SEJAHTERA` |
| `nilai_pagu` | DOUBLE | Package pagu. Can be 0 on some e-katalog rows even when `total_nilai` is large. | `0` |
| `total_nilai` | DOUBLE | Realized value, rupiah. | `1989200000` |
| `nilai_pdn` | DOUBLE | **Inferred:** portion flagged as produk dalam negeri. | `1989200000` |
| `nilai_umk` | DOUBLE | **Inferred:** portion flagged as UMK. | `1989200000` |
| `status_paket` | TEXT | Lifecycle label. 2025 includes `PAKET SELESAI`, `KONTRAK SELESAI`, `COMPLETED`, `ON PROCESS`, `PAYMENT OUTSIDE SYSTEM`, empty, and others. | `PAYMENT OUTSIDE SYSTEM` |
| `tahapan_pengadaan` | TEXT | 2025: Serah Terima, Kontrak, Pemilihan Selesai, Pemilihan Berlangsung. | `Serah Terima` |
| `jenis_pengadaan` | TEXT | Labels are not aligned with RUP: both `Barang` and `Pengadaan Barang` appear, and konsultansi is split into several more specific values. | `Barang` |
| `sumber_dana` | TEXT | Funding source. Uses both `,` and `;` as separators (`APBD,APBDP` and `APBD;APBDP`). | `APBD` |
| `metode_pengadaan` | TEXT | Includes a rare spelling variant `e-Purchasing` besides `E-Purchasing`. | `E-Purchasing` |
| `nama_instansi`, `satker`, `nama_paket`, `tahun`, `tahun_anggaran` |  | Same role as in RUP. |  |

### `realisasi_rup`

| Column | Type | Meaning | Example |
|---|---|---|---|
| `kode_rup` | TEXT | RUP id. Never empty in 2022-2026; one null in 2027. | `56027785` |
| `kode_realisasi` | TEXT | Realized package id(s). Empty when the RUP is not realized (all 4.52M rows in 2022; 3.85M in 2025). A single id joins to `realisasi.kode_paket`. **193,908 of the 2025 filled values are comma-separated lists of several ids** (sometimes mixed numeric and ULID). Split before joining (see [Relationships](#relationships-and-join-keys)). | `10030726000` or `01KCG5R2DVV2DJYCR7TQZRT1MF, 01KCG6BV17SD9YPARC26WBF38Q` |
| `status_rup` | TEXT | `RUP Terealisasikan` or `RUP Belum Terealisasikan`. In 2025 the realized count equals the number of non-empty `kode_realisasi`. In 2022 every row is unrealized in this table. | `RUP Terealisasikan` |
| `nilai_pagu_perencanaan` | DOUBLE | Planned pagu. Yearly sums match `rup.total_nilai` (same 1,198.052 T in 2025). | `1000000000` |
| `nilai_realisasi` | DOUBLE | Realized amount (0 when not realized). | `964000001` |
| `atensi` | TEXT | `Ya` / `Tidak`. **Inferred:** a site "needs attention" flag. It is not the same as `status_rup`. | `Tidak` |
| `tahapan_pengadaan` | TEXT | `RUP` for unrealized rows; otherwise Serah Terima / Kontrak / Pemilihan Selesai / Pemilihan Berlangsung. | `Pemilihan Selesai` |

### `packages`

| Column | Type | Meaning | Example |
|---|---|---|---|
| `source` | TEXT | `rup` or `realisasi`. | `rup` |
| `kode` | TEXT | `kode_rup` when `source = 'rup'`; `kode_paket` when `source = 'realisasi'`. | `62328677` |
| `kode_rup` | TEXT | Always the RUP id. For RUP rows it equals `kode`. For realisasi it may be empty, a single id, or several ids separated by `;`. | `62328677` |
| `sumber` | TEXT | For realisasi: the `sumber_transaksi` (E-Katalog Versi 5.0 is the largest slice). Null for RUP. | `E-Katalog Versi 6.0` |
| `unit` | TEXT | `package` (default realisasi), `item` (E-Katalog 5.0 split), or null (all RUP rows). | `package` |
| `order_value` | DOUBLE | For an item unit, the parent order's total; otherwise the same as `value`. |  |
| `nama_paket` | TEXT | Package (or item) name sent to Jev. | `Managed Service CCTV` |
| `norm` | TEXT | Lowercased, whitespace-collapsed name used as the Jev dedupe key. Many packages share one `norm` and therefore the same score. | `managed service cctv` |
| `instansi` | TEXT | Buying agency (Jev column name for `nama_instansi`). | `PROVINSI DKI JAKARTA` |
| `satker` | TEXT | Working unit. | `DINAS KOMUNIKASI, INFORMATIKA DAN STATISTIK - 2.16.2.20.0.00.01.0000` |
| `value` | DOUBLE | Package value used for scoring, rupiah (sum of `total_nilai` over the package's rows). ≥ 500,000,000 for `full_500jt`; Rp 100 juta through just under Rp 500 juta for `pemda_100jt` and `kl_100jt`. | `185295366144` |
| `jenis_pengadaan`, `metode_pengadaan` | TEXT | Carried from the source package. |  |
| `rup_view` | TEXT | `anggaran`, `kegiatan`, or null (realisasi). Reconstructed for the 100 juta rows from whether `kode_rup` exists in that year's Anggaran export. | `anggaran` |
| `category` | TEXT | Jev category. See below. | `Vision & surveillance` |
| `relevance` | INT | 0-100 fit with Intiva / Intek / eBdesk. See below. Same scale in every batch. | `80` |
| `cat_conf` | DOUBLE | Confidence of the category choice, 0-1 (observed min 0.11, max 1.00, median 1.00). No nulls. | `0.97` |
| `tahun` | INT | Year of the package. | `2026` |
| `score_batch` | TEXT | `full_500jt`, `pemda_100jt`, or `kl_100jt`. See the table above. | `pemda_100jt` |

#### Category values

These are the nine labels Jev was asked to choose from, with the definition used in scoring:

| Category | n packages | Value (T Rp) | Meaning |
|---|---:|---:|---|
| Others (non-tech) | 1,429,341 | 1,921.5 | Construction, vehicles, food, medical devices, ordinary advertising/printing/events, generic non-IT. Relevance never reaches 75 (max 74). |
| Supporting tech | 143,383 | 259.7 | IT hardware, network, data center, licences, IT maintenance. Not generic electrical or building equipment. |
| Automation & apps | 21,142 | 49.9 | Software development, web/mobile apps, sistem informasi, e-government, RPA. |
| Vision & surveillance | 6,846 | 30.1 | CCTV, video analytics, face recognition, ANPR/ETLE, monitoring drones. Not medical imaging. |
| Intelligence tools & cyber | 4,488 | 57.7 | Intelligence IT, lawful intercept, SIGINT, digital forensics, cyber, SOC, encryption. |
| Big Data & executive analytics | 2,940 | 7.5 | Data warehouse/lake, BI, executive dashboards, Satu Data. |
| Social media buzzer/amplification & opinion campaigns | 1,283 | 2.4 | Account management, social content, kontra narasi, amplification. Not ordinary iklan/reklame. |
| Intelijen & OSINT | 960 | 4.8 | OSINT, media monitoring, social-media intelligence, sentiment. Buying ad space is not OSINT. |
| AI & GenAI | 526 | 4.2 | AI, ML, generative AI, chatbots, agents, recommendation or predictive models. |

#### Relevance score

Jev scored each unique name on a 0-4 scale, and the table stores `round(score * 25)` as an integer 0-100 (not only the five anchor points). The anchors were:

| Score | Meaning |
|---:|---|
| 0 | Not relevant: non-technology goods or services, whoever the buyer is. |
| 25 | Generic IT the companies do not sell (plain PCs, printers, generic hardware, bandwidth, generic licences). |
| 50 | Adjacent IT they could bid on as part of a larger solution (sistem informasi, network/data center for an intelligence or analytics project, generic web apps). |
| 75 | Strong match to an offering (web/mobile apps, data analytics, CCTV/video analytics, cyber security, media monitoring). |
| 100 | Core offering: AI agents, big data/GenAI for executive decisions, social-media intelligence, buzzer/amplification, intelligence IT, lawful intercept, vision analytics. |

The buyer (police, military, any ministry) must not raise the score by itself.

Cutoffs used in this project:

| Band | realisasi n / value | rup n / value | Used for |
|---|---|---|---|
| ≥ 75 (high) | 2,577 / Rp 22.05 T | 6,475 / Rp 52.21 T | Detail crawl, headline package lists |
| 50-74 | 5,226 / Rp 28.38 T | 24,394 / Rp 70.81 T | Broader "relevant enough" rankings in some summaries |
| 25-49 | 30,359 / Rp 103.74 T | 121,888 / Rp 177.28 T | Generic / adjacent IT |
| < 25 | 252,045 / Rp 682.58 T | 1,167,945 / Rp 1,200.84 T | Mostly non-tech |

### Detail tables (important columns)

`packagedetails_rup`: `kind` is `Paket Penyedia` (3,149) or `Paket Swakelola` (94). `total_pagu` is BIGINT (example `1110000000000`). `jadwal_pemilihan_penyedia_mulai/akhir`, `jadwal_pelaksanaan_kontrak_mulai/akhir`, and `pemanfaatan_barang_jasa_mulai/akhir` are Indonesian month-year text such as `Januari 2026` or `Juni 2026` (month precision, not a date). `spesifikasi_pekerjaan`, `uraian_pekerjaan`, `volume_pekerjaan` are free text. `metode_pemilihan` follows the RUP methods; the 94 `nan` values are the swakelola rows (**inferred:** a missing value written as the string `nan`). `tahun_anggaran` is BIGINT, unlike the TEXT column on the raw tables.

`packagedetails_rup_sumber_dana`: `sumber_dana` is a single source per row (APBN 2,612, APBD 1,232, APBDP 315, BLUD 23, BLU 4, APBNP 3). `mak` is the budget account code (example `HB.2350.RAL.003.052.0A.532111`). `pagu` is BIGINT. `tahun_anggaran` is DOUBLE here. `klpd` is the agency name in title case.

`packagedetails_tender`: `nilai_pagu` / `nilai_hps` (Harga Perkiraan Sendiri), `metode_evaluasi` (most common: `Harga Terendah Sistem Gugur`), `metode_tender`, `kualifikasi_usaha` (Kecil / Menengah / Non Kecil / Besar), `kategori`, `cara_pembayaran` (Harga Satuan, Lumsum, …), `tanggal_tender` as a range text such as `02 Oct 2025 s/d 04 Nov 2025`. `kode_tender` often equals `kode_paket`.

`packagedetails_tender_jadwal`: `tahapan` (30 distinct stage names; every package has `Upload Dokumen Penawaran` and `Pemberian Penjelasan`), `urutan` (stage order), `mulai` / `akhir` as English datetimes such as `02 October 2025 11:00`. Built-in timestamp parsing of that format did not succeed in tests; treat them as text.

`packagedetails_ekatalog_barang`: `nama_produk`, `nama_kategori`, `kuantitas`, `harga_satuan` (contracted unit price, BIGINT), `harga_asli` (usually ≥ `harga_satuan`; **inferred:** list / original price), `subtotal`, `is_inovasi` (boolean; **inferred:** innovation-catalogue flag), `kode_produk` (UUID), `order_id` (often equals `kode_paket`).

`packagedetails_ekatalog_pesanan`: order header. `lokasi` is a **JSON array as text** (city/address). `nama_klpd`, `jenis_klpd`, `nama_satker`.

`packagedetails_ekatalog_rup`: `pagu_anggaran`, `total_tagihan` (billed amount), `termin` (installment number, usually `1`), `status` (for example `SELLER_PAID`, `PAYMENT_OUTSIDE_SYSTEM`, `DRAFT`, `SP2D_ISSUED`).

## Relationships and join keys

```mermaid
erDiagram
  rup ||--o| rup_kegiatan : "kode_rup (Kegiatan is a second view)"
  rup ||--o{ realisasi_rup : "kode_rup"
  rup ||--o{ packages_rup : "packages.kode = rup.kode_rup"
  rup_kegiatan ||--o{ packages_rup : "rup_view = kegiatan"
  realisasi ||--o{ packages_realisasi : "kode + sumber + tahun"
  realisasi_rup }o--o{ realisasi : "split kode_realisasi = kode_paket"
  realisasi }o--o| rup : "kode_rup (single or split on ;)"
  packages_rup ||--o| packagedetails_rup : "kode_rup"
  packagedetails_rup ||--o{ packagedetails_rup_sumber_dana : "kode_rup"
  packages_realisasi ||--o| packagedetails_tender : "Tender only"
  packagedetails_tender ||--o{ packagedetails_tender_jadwal : "kode_paket"
  packages_realisasi ||--o| packagedetails_ekatalog_pesanan : "E-Katalog 6.0 only"
  packagedetails_ekatalog_pesanan ||--o{ packagedetails_ekatalog_barang : "kode_paket"
  packagedetails_ekatalog_pesanan ||--o{ packagedetails_ekatalog_rup : "kode_paket"
```

Join rates below were measured with live SQL (LEFT JOIN to `SELECT DISTINCT` keys, not guesses). `EXISTS` inside `COUNT(*) FILTER` is unreliable in Basin SQL; `EXISTS` in `WHERE` is fine.

| Join | Keys | Match rate | Notes |
|---|---|---|---|
| `packages` (RUP, `rup_view='anggaran'`) → `rup` | `p.kode = r.kode_rup AND tahun` | 1,314,060 / 1,314,060 (**100%**) | Same for any-year. A naive join can still multiply a few 2023 rows because Anggaran 2023 repeats 74 `kode_rup` for unrelated packages. |
| `packages` (RUP, `rup_view='kegiatan'`) → `rup_kegiatan` | `p.kode = k.kode_rup AND tahun` | 6,642 / 6,642 (**100%**) | **0** of these keys are in `rup` Anggaran of the same year. |
| `packages` (realisasi) → `realisasi` | `p.kode = r.kode_paket AND p.sumber = r.sumber_transaksi AND tahun` | 290,207 / 290,207 (**100%**) | Also 100% on `kode`+`tahun` alone in this filtered table, but always include `sumber` when you leave `packages`. |
| `packages` (realisasi) `kode_rup` → `rup`, single ids, same year | `p.kode_rup = r.kode_rup AND tahun` | 245,039 / 286,490 (**85.5%**) | 2,634 null `kode_rup`, 1,083 multi-value (`;`). Any-year: 87.9%. A few hundred more match `rup_kegiatan` only. |
| `realisasi` 2025 `kode_rup` → `rup`, single ids, same year | same | 3,465,042 / 4,598,172 (**75.4%**) | 297,756 null, 17,897 multi-value. Any-year only rises to 75.5%. A large double join without filtering `tahun` on both sides was rejected (`60104 Unprocessable Entity`). |
| `realisasi_rup` → `rup` | `kode_rup` + `tahun` | **100%** in 2022-2026 | 2027: 4,169 / 4,177 same year, 1 null, 1 matches another year, 6 match neither. |
| `realisasi_rup.kode_realisasi` → `realisasi.kode_paket`, raw string | equality, 2025 | 1,377,711 / 1,571,619 (**87.7%**) | The 193,908 misses are **comma-separated lists**, not type mismatches. 2022 is 0%: every `kode_realisasi` is empty. |
| Same join after `trim(unnest(string_to_array(kode_realisasi, ',')))` | 2025 | 2,316,801 / 2,316,801 (**100%**) | This form of `UNNEST` worked in live tests. |
| Relevant RUP (`source='rup'`, relevance ≥ 75) → `packagedetails_rup` | `p.kode = d.kode_rup` | 2,473 / 2,521 (**98.1%**) | The 48 misses all exist in `rup_kegiatan` (4 of them also in `rup`). |
| Relevant Tender → `packagedetails_tender` (+ jadwal) | `p.kode = t.kode_paket` | 313 / 313 (**100%**) | |
| Relevant E-Katalog 6.0 → `packagedetails_ekatalog_*` | `p.kode` | 567 / 567 (**100%**) | pesanan, barang and ekatalog_rup all present. |
| Relevant E-Katalog 5.0 (1,514), Pencatatan Non Tender (87) |  | **0%** | No detail page on the source site. |
| Relevant Non Tender (96) → tender detail |  | 1 row | Treat as an **id collision**, not a real tender. Do not use Non Tender detail. |

The fetch log records **302** `kode_rup` whose `/rup/detail` body was empty (relevant RUP packages plus `kode_rup` taken from relevant realisasi, after splitting `;`). Those rows are not in `packagedetails_rup`. Of the 2,521 relevant RUP packages, that gap is the 48 above.

### Gotchas

- **Key types.** `kode_rup`, `kode_paket`, `kode`, `kode_realisasi` are all TEXT. No int-versus-text mismatch showed up once lists were split. `tahun` is INT. `tahun_anggaran` is TEXT on the raw tables, BIGINT on most detail tables, and DOUBLE on `packagedetails_rup_sumber_dana` — CAST if you join it.
- **Do not join realisasi on `kode_paket` alone** once you leave `packages`. The same code can identify unrelated packages in different `sumber_transaksi` (Tender, Non Tender, E-Katalog, Pencatatan, Toko Daring).
- **Multi-value keys.** `realisasi.kode_rup` and `packages.kode_rup` (realisasi) may contain several ids separated by `;`. `realisasi_rup.kode_realisasi` may contain several ids separated by `,` (and spaces). Split before joining. A literal `;` in a SQL string is rejected by the Worker ("only one statement per call"); use `position(chr(59) IN col) > 0` or `chr(59)` when you need the character.
- **Duplicate `kode_rup` in RUP 2022-2023.** In 2022, 108,285 codes appear twice (always two rows, two different instansi, names and values). Example: `30031593` is both a Kemendag honorarium and a Kalimantan Barat office-supplies package. 2023 has 74 such codes (example `38261192`). 2024-2027 are unique within a year. Joins that do not also use instansi or name can fan out in those two years.
- **Realisasi duplicates.** 2023 keeps one fully identical duplicate row (the site total includes it). Repeats of `(kode_paket, sumber_transaksi, nama_paket, total_nilai)` also appear, mostly in Simpel Pencatatan (1,674 groups) and Pencatatan Non Tender. E-Katalog 5.0 naturally has many item rows per `kode_paket`.
- **E-katalog vs tender.** Use `packages.sumber` (or `realisasi.sumber_transaksi`) to pick the right details table. E-Katalog 5.0 has no ekatalog detail. Tender details exist only for Tender. The random-sample half of `packagedetails_tender` is mostly `Pekerjaan Konstruksi` (6,999 / 10,336) and is not a tech catalogue.
- **Float sums.** Money on the raw tables and `packages` is DOUBLE. A 2025 `sum(total_nilai)` on `realisasi` and `sum(nilai_realisasi)` on `realisasi_rup` disagreed with the local parquet by 1-2 rupiah. Prefer rounding to rupiah, or use the BIGINT pagu columns on the detail tables when they apply.
- **Label drift.** `jenis_pengadaan` and `sumber_dana` are not coded consistently across tables. RUP joins multiple funding sources with `;`; realisasi uses both `,` and `;`. Realisasi has both `E-Purchasing` and `e-Purchasing`.
- **2022 `realisasi_rup`** has no realized side (`kode_realisasi` all empty, `nilai_realisasi` sums to 0), even though `realisasi` 2022 has 2.07M rows.
- **`satker`** already merges `nama_satuan_kerja` and `nama_satker`. Use it.

## How to read and query

Each query below was run successfully against the MCP. A short note says what question it answers.

**1. Market size per year** — planned pagu versus realized spend, side by side, not added together.

```sql
SELECT src, tahun, n, nilai_t FROM (
  SELECT 'rup' AS src, tahun, count(*) AS n, round(sum(total_nilai)/1e12, 3) AS nilai_t
  FROM inaproc.rup GROUP BY tahun
  UNION ALL
  SELECT 'realisasi', tahun, count(*), round(sum(total_nilai)/1e12, 3)
  FROM inaproc.realisasi GROUP BY tahun
) ORDER BY src, tahun;
```

**2. Top instansi for AI and intelligence categories** (relevance ≥ 75). Polri, Kejaksaan, Kemhan and BNN dominate the list. Keep `source` in the grouping so plan and spend stay separate.

```sql
SELECT instansi, category, source, count(*) AS n, round(sum(value)/1e9, 1) AS nilai_miliar
FROM inaproc.packages
WHERE relevance >= 75
  AND category IN ('AI & GenAI', 'Intelijen & OSINT', 'Intelligence tools & cyber')
GROUP BY instansi, category, source
ORDER BY nilai_miliar DESC
LIMIT 20;
```

**3. Top vendors (competitors)** on high-relevance realized packages. `nama_penyedia` lives on `realisasi`. Restrict to `unit = 'package'` so E-Katalog 5.0 item splits do not inflate the sum, and include `sumber` in the join.

```sql
SELECT r.nama_penyedia, count(DISTINCT p.kode || '|' || p.sumber) AS n_paket,
       round(sum(p.value)/1e9, 1) AS nilai_miliar
FROM inaproc.packages p
JOIN (SELECT DISTINCT kode_paket, tahun, sumber_transaksi, nama_penyedia FROM inaproc.realisasi) r
  ON r.kode_paket = p.kode AND r.tahun = p.tahun AND r.sumber_transaksi = p.sumber
WHERE p.source = 'realisasi' AND p.relevance >= 75 AND p.unit = 'package'
GROUP BY r.nama_penyedia
ORDER BY nilai_miliar DESC
LIMIT 20;
```

**4. Upcoming RUP 2026-2027 not yet marked realized**, in the core tech categories, with the contract window from RUP detail.

```sql
SELECT p.tahun, p.instansi, p.category, p.relevance, p.value,
       d.jadwal_pelaksanaan_kontrak_mulai, d.jadwal_pelaksanaan_kontrak_akhir,
       left(p.nama_paket, 80) AS nama
FROM inaproc.packages p
LEFT JOIN inaproc.packagedetails_rup d ON d.kode_rup = p.kode
LEFT JOIN inaproc.realisasi_rup rr
  ON rr.kode_rup = p.kode AND rr.status_rup = 'RUP Terealisasikan'
WHERE p.source = 'rup' AND p.tahun >= 2026 AND p.relevance >= 75
  AND p.category IN ('AI & GenAI', 'Vision & surveillance', 'Intelijen & OSINT',
                     'Intelligence tools & cyber', 'Big Data & executive analytics')
  AND rr.kode_rup IS NULL
ORDER BY p.value DESC
LIMIT 15;
```

**5. Planned pagu versus realization** at RUP level (`realisasi_rup`). 2022 has no realized side in this table.

```sql
SELECT tahun,
       count(*) AS n_rup,
       count(*) FILTER (WHERE status_rup = 'RUP Terealisasikan') AS n_realized,
       round(sum(nilai_pagu_perencanaan)/1e12, 3) AS pagu_t,
       round(sum(nilai_realisasi)/1e12, 3) AS realisasi_t
FROM inaproc.realisasi_rup
GROUP BY tahun
ORDER BY tahun;
```

**6. Contract and selection window** from the RUP jadwal (Indonesian month-year text, month precision). Duration is the span between `jadwal_pelaksanaan_kontrak_mulai` and `_akhir` (for example Januari 2026-Juni 2026). There is no reliable built-in parser for these strings.

```sql
SELECT p.tahun, p.instansi, p.category, p.value,
       d.jadwal_pemilihan_penyedia_mulai, d.jadwal_pemilihan_penyedia_akhir,
       d.jadwal_pelaksanaan_kontrak_mulai, d.jadwal_pelaksanaan_kontrak_akhir,
       left(p.nama_paket, 70) AS nama
FROM inaproc.packages p
JOIN inaproc.packagedetails_rup d ON d.kode_rup = p.kode
WHERE p.source = 'rup' AND p.relevance >= 75 AND p.tahun = 2026
  AND p.category IN ('AI & GenAI', 'Vision & surveillance', 'Intelijen & OSINT',
                     'Intelligence tools & cyber', 'Big Data & executive analytics')
ORDER BY p.value DESC
LIMIT 15;
```

**7. Funding-source split** for high-relevance RUP, from the MAK-level detail (one package can contribute to several sources). Among those with detail, APBN is Rp 48.95 T, APBD Rp 1.11 T, APBNP Rp 202.6 M, APBDP Rp 185.5 M.

```sql
SELECT s.sumber_dana, count(DISTINCT s.kode_rup) AS n, round(sum(s.pagu)/1e9, 1) AS pagu_miliar
FROM inaproc.packages p
JOIN inaproc.packagedetails_rup_sumber_dana s ON s.kode_rup = p.kode
WHERE p.source = 'rup' AND p.relevance >= 75
GROUP BY s.sumber_dana
ORDER BY pagu_miliar DESC;
```

**8. Tender contract-signing stage** for high-relevance Tender packages. Dates are English datetimes on `packagedetails_tender_jadwal`.

```sql
SELECT t.instansi, t.nilai_pagu, j.tahapan, j.mulai, j.akhir, left(t.nama_tender, 70) AS nama
FROM inaproc.packages p
JOIN inaproc.packagedetails_tender t ON t.kode_paket = p.kode
JOIN inaproc.packagedetails_tender_jadwal j ON j.kode_paket = p.kode
WHERE p.source = 'realisasi' AND p.relevance >= 75 AND p.sumber = 'Tender'
  AND j.tahapan = 'Penandatanganan Kontrak'
ORDER BY t.nilai_pagu DESC
LIMIT 12;
```

**9. High-relevance mix by category and source.**

```sql
SELECT category, source, count(*) AS n, round(sum(value)/1e9, 1) AS nilai_miliar
FROM inaproc.packages
WHERE relevance >= 75
GROUP BY category, source
ORDER BY nilai_miliar DESC;
```

**10. Largest e-katalog items** among high-relevance E-Katalog 6.0 packages.

```sql
SELECT p.instansi, b.nama_produk, b.kuantitas, b.harga_satuan, b.subtotal, p.category, p.relevance
FROM inaproc.packages p
JOIN inaproc.packagedetails_ekatalog_barang b ON b.kode_paket = p.kode
WHERE p.source = 'realisasi' AND p.relevance >= 75 AND p.sumber = 'E-Katalog Versi 6.0'
ORDER BY b.subtotal DESC
LIMIT 15;
```

**11. Join realized RUP ids when `kode_realisasi` holds a comma-separated list.** After the split, every 2025 id matched a `realisasi.kode_paket`.

```sql
WITH split AS (
  SELECT rr.kode_rup, rr.tahun,
         trim(unnest(string_to_array(rr.kode_realisasi, ','))) AS kode_paket,
         rr.nilai_pagu_perencanaan, rr.nilai_realisasi
  FROM inaproc.realisasi_rup rr
  WHERE rr.tahun = 2025
    AND rr.kode_realisasi IS NOT NULL AND rr.kode_realisasi <> ''
)
SELECT s.kode_rup, s.kode_paket, r.nama_penyedia, r.total_nilai, r.sumber_transaksi
FROM split s
JOIN inaproc.realisasi r
  ON r.kode_paket = s.kode_paket AND r.tahun = s.tahun
LIMIT 50;
```

**12. Detail coverage for high-relevance RUP** (2,473 of 2,521 have a detail row).

```sql
SELECT count(*) AS pkg_rup_ge75, count(d.kode_rup) AS with_detail
FROM inaproc.packages p
LEFT JOIN inaproc.packagedetails_rup d ON d.kode_rup = p.kode
WHERE p.source = 'rup' AND p.relevance >= 75;
```

## SQL dialect limits

Basin SQL is a DataFusion dialect. These limits were checked live (not only copied from docs):

Works:

- JOIN, CTE (`WITH`), `UNION ALL`, `GROUP BY`, `FILTER (WHERE …)` on ordinary predicates, window functions with an inline `OVER`, `QUALIFY`, `ILIKE`, `regexp_like`, `string_agg`, `try_cast`, `approx_*` including `approx_percentile_cont`, `percentile_cont(…) WITHIN GROUP`, `left`, `position`, `chr`, `string_to_array`.
- `EXISTS` / `NOT EXISTS` in `WHERE`.
- `unnest(string_to_array(col, delim))` when the query also reads a table. Cloudflare's docs list `UNNEST` as unsupported, but this form succeeded and is what makes the `kode_realisasi` split work. A query that is only `SELECT unnest(...)` (no table) is rejected ("query must reference at least one table").

Does not work, or is unsafe:

| What | What happened |
|---|---|
| `PIVOT` | `unsupported feature: PIVOT is not supported` |
| `SELECT * EXCLUDE (col)` | `unsupported feature: EXCLUDE modifier on wildcard is not supported` |
| Named `WINDOW` clause | `unsupported feature: WINDOW clause is not supported` (inline `OVER` is fine) |
| `NOT IN (SELECT …)` when the column can be null | Rejected; use `NOT EXISTS` |
| `approx_percentile` | Invalid; the working name is `approx_percentile_cont` |
| `percentile_disc` / `listagg` | Invalid (`percentile_cont` and `string_agg` work) |
| `COUNT(*) FILTER (WHERE EXISTS (…))` | Either "duplicate unqualified field name" when several such expressions appear, or "Physical plan does not support logical expression Exists". Rewrite as a `LEFT JOIN` to distinct keys and `count(joined_key)`. |
| A literal `;` anywhere in the SQL text, including inside a string | The Worker splits on `;` and returns "only one statement per call". Write `chr(59)` or `'%' \|\| chr(59) \|\| '%'` instead of `';'`. |
| `to_date` / `to_timestamp` on `Januari 2026` or `02 October 2025 11:00` | Failed to parse (invalid characters). `try_cast(mulai AS TIMESTAMP)` returned NULL. Keep those columns as text. |
| Heavy multi-way joins on the full raw tables | Can fail with `60104 Unprocessable Entity`. Filter `tahun` on every side, join to `SELECT DISTINCT` keys, and prefer starting from `packages`. |
| `LIMIT` above 5,000 | Basin allows up to 10,000; the Worker still returns at most 5,000 rows and sets `truncated: true`. |

## Tips

- Filter on `tahun` and pick only the columns you need. Billing is per byte scanned, with a 10 MB minimum per query.
- Don't add RUP values (plans) to realisasi values (spend). Show them side by side.
- Use `satker` (it already merges `nama_satuan_kerja` and `nama_satker`).
- Always carry `sumber` / `sumber_transaksi` when joining realisasi package ids.
- For high-relevance work, start from `packages` with `relevance >= 75`, then join details.
