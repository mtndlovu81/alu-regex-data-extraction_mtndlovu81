# REGEX HACKATHON - DATA EXTRACTION
## Unclaimed Royalties Search Tool

### Overview
This program reads raw text from CMO (Collective Management Organization) dumps, extracts royalty records with regex, searches those records by artist, writer name, or IPI, and appends each query result to `output/sample-output.json`.

### What the program does
1. Reads `input/raw-text.txt` and splits it into record blocks.
2. Skips known malformed or malicious rows.
3. Extracts metadata such as:
   - artist
   - work title
   - publisher
   - writers and IPIs
   - royalty amount
   - source feed label
   - email
   - credit card numbers
   - phone numbers
   - URLs
4. Normalizes missing values to explicit placeholders such as `MISSING_ARTIST`, `MISSING_PUBLISHER`, and `MISSING_WRITER_NAME`.
5. Extracts and masks sensitive fields for display, including `email` and `credit_card_number`.
6. Searches the parsed records for a query and returns matches by `artist`, `writer`, or both.
7. Writes each query result to `output/sample-output.json` with an `accessed_at` timestamp.

### Sensitive data handling
The program masks sensitive values when they are present:
- `email` is shown as a masked value such as `m***@sonybmg.com`
- `credit_card_number` is shown as a masked value such as `**** **** **** 1111`
- Missing values are stored as `MISSING_EMAIL` and `MISSING_CREDIT_CARD_NUMBER`

### ALU login and admin access
Before searching the catalogue, the program requires an ALU-valid email.
The admin list is loaded from `input/raw-text.txt`, and the program supports two access paths:
1. Choose an admin from the listed entries
2. Enter an ALU email directly

Only ALU email domains are accepted:
- `@alueducation.com`
- `@alumni.alueducation.com`
- `@si.alueducation.com`

Non-ALU admins or non-ALU email entries are rejected and cannot proceed to the search menu.

### Search behavior
A query can be:
- an artist name, such as `Taylor Swift`
- a writer name, such as `Mark Ronson`
- an IPI number, such as `00412835901`

Results include:
- the matching records
- `matched_by` to show whether a record matched on `artist`, `writer`, or both
- `matched_writers`
- `query_total_unclaimed`
- `writer_total_unclaimed`

### CLI usage
Run the program interactively:

```bash
python3 src/main.py
```

You will first be prompted to authenticate. You can either:
- select an admin from the list loaded from `input/raw-text.txt`
- enter an ALU email directly

After successful login, you can type a search query at the prompt, or enter `exit`, `quit`, or `q` to stop.

Run a single query without interactive input:

```bash
python3 src/main.py "Taylor Swift"
```

> The single-query path is still available, but the login gate is enforced in interactive mode.

### Output format
Each run prints a JSON payload to the terminal and appends the same payload to `output/sample-output.json`.

Example fields in a saved result:

```json
{
  "query": "Mark Ronson",
  "records": [
    {
      "artist": "Bruno Mars",
      "work_title": "Uptown Funk",
      "amount": 31445.88,
      "publisher": ["Sony BMG"],
      "writers": [
        {
          "name": "Mark Ronson",
          "ipi": "00305912840",
          "ownership_share": 50.0,
          "unclaimed_amount": 15722.94,
          "claimed": false
        }
      ],
      "source": "SESAC_DIGITAL",
      "phone_numbers": ["+1 310 555 0020", "+44 7911 123456"],
      "urls": ["https://sesac.com/repertory?q=uptown+funk"],
      "email": "m***@sonybmg.com",
      "credit_card_number": "**** **** **** 1111",
      "accessed_by": "a***@alueducation.com",
      "matched_by": ["writer"],
      "matched_writers": ["Mark Ronson"]
    }
  ],
  "summary": {
    "writer_total_unclaimed": 15722.94,
    "query_total_unclaimed": 15722.94,
    "records_found": 1
  },
  "accessed_at": "2026-05-24T13:52:16+00:00"
}
```

### Notes
- The parser is regex-based and tailored for royalty export text, not generic JSON parsing.
- The raw dataset contains fictional, malformed, and malicious examples; those are filtered out before parsing.
- `output/sample-output.json` is append-only, so each query adds a new result entry.

### DISCLAIMERS AND NOTICES
This program uses AI-generated data that mimics real-world CMO exports. All data is fictional and does not reflect actual data about the individuals mentioned in the dataset.

### COPYRIGHT
Built by [Mthabisi Ndlovu](https://github.com/mtndlovu81)
