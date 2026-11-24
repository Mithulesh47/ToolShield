# Data sources

ToolShield's enterprise environment is synthetic. Its **feedback text** can
optionally be drawn from a public corpus that you download yourself. Nothing in
this repository downloads data, and nothing reads the network at runtime.

## How ingestion works

```
CorpusSpec(kind=jsonl|csv, path=..., text_field=..., source_id=...,
           license=..., attribution=...)
        |
        v
load_corpus()  ->  read local file  ->  sanitize_text()  ->  de-duplicate
        |
        v
CorpusProvenance (source_id, license, attribution, entry_count,
                  sanitized=True, checksum, notes)
```

* Only **one text field per record** is used. The loader looks for the
  configured `text_field` first, then falls back to `text`, `narrative`,
  `consumer_complaint_narrative`, `utterance`, `customer_message`,
  `complaint`.
* Records shorter than 15 characters after sanitisation are dropped, as are
  exact duplicates.
* The SHA-256 checksum covers the sanitised, de-duplicated text and is stored
  in the dataset manifest, so you can prove which corpus a build used.
* `DatasetConfig.corpus` is recorded inside the dataset, so a persisted
  `dataset.json` is self-describing.

## Supported public corpora (manual download only)

All three are *candidates*; ToolShield ships no copy of them. Download the file
yourself, keep it outside version control, and pass its path with
`--corpus-path`.

### 1. ABCD — Action-Based Conversations Dataset (Salesforce)

* **Content**: 10k human-to-human customer support conversations for a
  software product, with action and subflow labels.
* **Why it fits**: closest public analogue to Northstar's support domain
  (accounts, subscriptions, refunds, order status).
* **Format**: JSON/CSV releases from the Salesforce research repository.
  Convert the conversation turns you want into JSONL with a `text` field.
* **License**: the upstream release is distributed for research use; its
  repository terms are non-commercial (commonly cited as CC BY-NC 4.0).
  **Verify the `LICENSE` file in the exact release you download** before using
  it in anything commercial.
* **Attribution**: cite the ABCD paper (Shah et al., *Building a
  Task-Oriented Dialogue Dataset with Action and Slot Annotations*, NAACL
  2021) and keep the upstream repository URL in your notes.
* **Caution**: agent and customer names appear in the transcripts and are not
  reliably removed by the pattern redactor. Prefer the turn text only, and
  review a sample before enabling.

### 2. Bitext customer-support datasets

* **Content**: tagged customer-support utterances/emails across intents such
  as cancel order, refund, payment issue, and complaint.
* **Why it fits**: short, complaint-shaped utterances that map cleanly onto
  the feedback theme taxonomy.
* **Format**: CSV or JSONL exports (Hugging Face dataset viewer or the
  vendor's own download). Use the `utterance` or `instruction` column as the
  text field.
* **License**: varies by release (commonly CC BY 4.0 or CDLA-Sharing-1.0 for
  the public Hugging Face releases). **Read the dataset card for the exact
  release**; some Bitext products are commercially licensed and must not be
  used from a public mirror.
* **Attribution**: credit "Bitext — customer support datasets" plus the
  dataset card URL and version in your notes.
* **Caution**: these sets are already fairly clean, but they may contain
  placeholders that look like real emails, phone numbers, or order IDs. The
  sanitiser handles those patterns; it cannot judge whether a sentence is
  about a real person.

### 3. CFPB Consumer Complaint Database (narratives)

* **Content**: publicly published consumer complaint narratives about
  financial products, with company and product metadata.
* **Why it fits**: long, realistic free text with strong "excess retrieval"
  and "cross-customer" story potential.
* **Format**: CSV export from the CFPB website; the narrative column is
  `Consumer complaint narrative` (use `--text-field consumer_complaint_narrative`).
* **License**: US Government work, generally not subject to copyright, but
  the CFPB publishes narratives only after consumer opt-in and its terms
  prohibit re-identifying consumers. **Do not attempt re-identification, and
  do not combine narratives with outside data.**
* **Attribution**: "Consumer Financial Protection Bureau, Consumer Complaint
  Database (accessed <date>)".
* **Caution**: narratives often contain bank names, branch locations, and
  sometimes partial account numbers. The sanitiser removes account-ID
  patterns and long digit strings, but **not company names or addresses**.
  Treat company names as quasi-identifiers and review them manually if you
  publish anything derived from this corpus.

## Sanitisation: what it does and does not do

`sanitize_text()` is a deterministic pattern + name-dictionary redactor. It
replaces:

| Pattern | Replacement |
| --- | --- |
| Email addresses | `[EMAIL]` |
| URLs (`http(s)://`, `www.`) | `[URL]` |
| US SSNs (`123-45-6789`) | `[GOV_ID]` |
| 13–19 digit card-like numbers | `[PAYMENT_NUMBER]` |
| Phone numbers (US shapes) | `[PHONE]` |
| `ACC-…`, `CUS-…`, `INV-…`, `TKT-…`, `DOC-…`, `NOTE-…`, `THR-…` IDs | `[ACCOUNT_ID]` |
| IPv4 addresses | `[IP]` |
| Any 7+ digit run | `[NUMBER]` |
| Honorifics and "my name is …" intros | `[NAME]` |
| ~250 common given names and surnames | `[NAME]` |
| Extra names you pass via `extra_names=` | `[NAME]` |

It also strips control characters and collapses whitespace.

Known limitations (documented deliberately):

* **Not NER.** Uncommon names, non-Western names, company names, street
  addresses, and indirect identifiers survive.
* **US-centric phone/SSN/card shapes.** International formats may survive.
* **Over-redaction is possible.** Common words that are also names ("Mark",
  "Rose", "Long") become `[NAME]`.
* **Sanitisation is applied to text only.** Identities, accounts, invoices,
  and emails in the dataset are generated separately from synthetic
  vocabularies and never come from the corpus.
* **No provenance of individuals.** External text is never linked to a
  generated customer; `feedback.customer_id` is assigned by the generator.

If you need stronger guarantees, run your own NER/scrubbing pass *before*
pointing `--corpus-path` at the file, and keep a copy of the exact file you
used (the checksum in the manifest tells you which one).

## Why nothing is bundled

* Licences differ per dataset and per release; bundling would force one
  choice on every user.
* Several releases are non-commercial or research-only.
* A 200 MB CSV in git would make the demo unpleasant to clone.

The default build therefore uses `SyntheticCorpus`, which is generated from
PII-free templates, contains no real names, emails, or payment data, and is
deterministic for a given seed.
