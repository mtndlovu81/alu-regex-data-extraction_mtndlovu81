#!/usr/bin/env python3
"""Missing Royalties Search Tool (extracts data from CMO text dump)."""

import json
import re
import sys
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INPUT_PATH = BASE_DIR.parent / "input" / "raw-text.txt"
OUTPUT_PATH = BASE_DIR.parent / "output" / "sample-output.json"

CURRENCY_PATTERN = re.compile(r'(?P<symbol>\$|€|£|R|A\$)\s*(?P<amount>[0-9][0-9,]*(?:\.\d{2})?)', re.IGNORECASE)
PUBLISHER_PATTERN = re.compile(r'(?im)^(?:PUBLISHER|label|publisher|sub-pub)\s*[:=]?\s*(.+?)\s*$')
WRITER_SPLIT_PATTERN = re.compile(r'([A-Za-z][A-Za-z\' .-]+?)\s+(\d{1,3})%')
PHONE_PATTERN = re.compile(r'(?:(?:\+\d{1,3}[\s-]?)?(?:\(?\d{2,4}\)?[\s\-.]?){1,2}\d{3,6})')
URL_PATTERN = re.compile(r'https?://[^\s<>"]+')
EMAIL_PATTERN = re.compile(r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b')
CREDIT_CARD_PATTERN = re.compile(r'(?<!\d)(?:\d[ -]*?){13,19}(?!\d)')
ALU_EMAIL_DOMAINS = {'alueducation.com', 'alumni.alueducation.com', 'si.alueducation.com'}


def clean_text(value):
    """Normalize whitespace and return a trimmed string."""
    return re.sub(r'\s+', ' ', value or '').strip()


def safe_decimal(value):
    """Convert a numeric string to Decimal and fall back safely on invalid input."""
    try:
        return Decimal(str(value).replace(',', ''))
    except (InvalidOperation, AttributeError, TypeError):
        return Decimal('0.00')


def to_money(value):
    """Convert a Decimal-like value to a 2-decimal float."""
    return float(Decimal(str(value)).quantize(Decimal('0.01')))


def extract_amount(block):
    """Extract the royalty amount from a record block."""
    usd_parenthetical = re.search(
        r'\((?:USD\s*:)?\s*(?:\$|€|£|R|A\$)\s*([0-9][0-9,]*(?:\.\d{2})?)\)',
        block,
        flags=re.IGNORECASE,
    )
    if usd_parenthetical:
        return to_money(safe_decimal(usd_parenthetical.group(1)))

    # Prefer explicit labels first, then fall back to the first currency token.
    explicit_patterns = [
        r'(?:UNCLAIMED_TOTAL|UNCLAIMED_AMT|UNCLAIMED|ROYALTIES_UNRECONCILED|ROYALTIES|ROYALTY|ROYALTY_AMOUNT|ROYALTIES_AUD|AMT)\s*[:=]?\s*(?:USD\s*)?(?:\$|€|£|R|A\$)\s*([0-9][0-9,]*(?:\.\d{2})?)',
        r'(?:ROYALTY|UNCLAIMED|ROYALTIES|AMT)\s*[:=]?\s*(?:USD\s*)?(?:\$|€|£|R|A\$)\s*([0-9][0-9,]*(?:\.\d{2})?)',
    ]

    for pattern in explicit_patterns:
        match = re.search(pattern, block, flags=re.IGNORECASE)
        if match:
            return to_money(safe_decimal(match.group(1)))

    match = CURRENCY_PATTERN.search(block)
    if match:
        return to_money(safe_decimal(match.group('amount')))

    return 0.0


def extract_artist(block):
    """Extract the artist name from a record block."""
    artist_match = re.search(r'(?im)^(?:ARTIST|artist)\s*[:=]\s*(.+?)\s*$', block)
    if artist_match:
        return clean_text(artist_match.group(1))

    quoted_artist_match = re.search(r'(?im)artist\s*=\s*"([^"]+)"', block)
    if quoted_artist_match:
        return clean_text(quoted_artist_match.group(1))

    artist_colon_match = re.search(r'(?im)artist\s*[:=]\s*(.+?)(?:\n|$)', block)
    if artist_colon_match:
        return clean_text(artist_colon_match.group(1))

    feat_match = re.search(r'feat_artist\s*=\s*"([^"]+)"', block, flags=re.IGNORECASE)
    if feat_match:
        return clean_text(feat_match.group(1))

    return 'Unknown Artist'


def extract_title(block):
    """Extract the work title from a record block."""
    for pattern in [
        r'work_title\s*=\s*"([^"]+)"',
        r'track\s*=\s*"([^"]+)"',
        r'WORK:\s*"([^"]+)"',
        r'track\s*:\s*"([^"]+)"',
    ]:
        match = re.search(pattern, block, flags=re.IGNORECASE)
        if match:
            return clean_text(match.group(1))

    return 'Untitled Work'


def split_publishers(chunk):
    """Split a publisher field into individual publisher names."""
    chunk = clean_text(chunk)
    if not chunk:
        return []
    chunk = re.sub(r'\bSub-pub\b[:=]?\s*', '', chunk, flags=re.IGNORECASE)
    parts = re.split(r'\s*(?:/|\|)\s*', chunk)
    publishers = []
    for part in parts:
        part = clean_text(part)
        if not part:
            continue
        if part.lower().startswith('upc:'):
            continue
        if part.lower().startswith('publisher:'):
            part = part.split(':', 1)[1].strip()
        publishers.append(part)
    return publishers


def extract_publishers(block):
    """Extract publisher names from a record block."""
    publishers = []
    for line in block.splitlines():
        if re.search(r'(?i)publisher|label|sub-pub', line):
            for match in PUBLISHER_PATTERN.finditer(line):
                publishers.extend(split_publishers(match.group(1)))

    cleaned = []
    seen = set()
    for publisher in publishers:
        publisher = clean_text(publisher)
        if not publisher:
            continue
        if publisher.lower().startswith('upc:'):
            continue
        if publisher not in seen:
            seen.add(publisher)
            cleaned.append(publisher)
    return cleaned


def extract_writer_splits(block):
    """Parse explicit writer split percentages when the source block contains them."""
    writer_splits = {}
    match = re.search(r'WRITER_SPLITS\s*:\s*(.+)$', block, flags=re.IGNORECASE | re.MULTILINE)
    if not match:
        return writer_splits

    raw = match.group(1)
    candidates = WRITER_SPLIT_PATTERN.findall(raw)
    for name, pct in candidates:
        writer_splits[normalize_name(name)] = float(pct)
    return writer_splits


def normalize_name(value):
    """Normalize writer names so split percentages can be matched reliably."""
    return clean_text(value).lower().replace('.', '').replace('  ', ' ')


def parse_writer_list(block):
    """Extract writer names and IPIs from a record block."""
    json_match = re.search(r'(?im)writers\s*:\s*(\[[\s\S]*?\])', block)
    if json_match:
        try:
            data = json.loads(json_match.group(1))
        except json.JSONDecodeError:
            data = []
        writers = []
        for item in data:
            if isinstance(item, dict):
                name = clean_text(item.get('name', ''))
                ipi = clean_text(item.get('ipi', ''))
                if name:
                    writers.append({'name': name, 'ipi': ipi, 'ownership_share': 0.0, 'unclaimed_amount': 0.0, 'claimed': False})
        if writers:
            return writers

    # Fall back to a line-based parse when the block does not include JSON writers.
    writers_line = re.search(r'(?im)writers\s*:\s*(.+?)(?:\n|$)', block)
    if writers_line:
        raw = writers_line.group(1).strip()
        entries = [part.strip() for part in re.split(r'\s*\|\s*', raw) if part.strip()]
        writers = []
        for entry in entries:
            name = re.sub(r'\s*\(IPI\s*[0-9]{9,11}\)\s*$', '', entry, flags=re.IGNORECASE).strip()
            ipi_match = re.search(r'IPI\s*([0-9]{9,11})', entry, flags=re.IGNORECASE)
            ipi = ipi_match.group(1) if ipi_match else ''
            if name:
                writers.append({'name': clean_text(name), 'ipi': ipi, 'ownership_share': 0.0, 'unclaimed_amount': 0.0, 'claimed': False})
        if writers:
            return writers

    ipi_pattern = re.compile(r'(?im)(?:CO-WRITER IPI|IPI(?:/CAE)?|(?:^|\|\s*))\s*[:=]?\s*([0-9]{9,11})\s*\(([^)]+)\)')
    writers = []
    for match in ipi_pattern.finditer(block):
        ipi = match.group(1)
        name = clean_text(match.group(2) or '')
        if not name:
            name = 'Unknown Writer'
        writers.append({'name': name, 'ipi': ipi, 'ownership_share': 0.0, 'unclaimed_amount': 0.0, 'claimed': False})

    unique = []
    seen = set()
    for writer in writers:
        key = (writer['name'], writer['ipi'])
        if key not in seen:
            seen.add(key)
            unique.append(writer)
    return unique


def assign_writer_amounts(record, block):
    """Assign writer ownership shares and unclaimed amounts to the record."""
    writers = record['writers']
    if not writers:
        return

    split_percentages = extract_writer_splits(block)
    amount = Decimal(str(record['amount']))

    if split_percentages:
        for writer in writers:
            pct = split_percentages.get(normalize_name(writer['name']), 0.0)
            writer['ownership_share'] = pct
    else:
        share = Decimal('100') / Decimal(len(writers))
        for writer in writers:
            writer['ownership_share'] = float(share)

    for writer in writers:
        pct = Decimal(str(writer['ownership_share']))
        writer['unclaimed_amount'] = to_money(amount * pct / Decimal('100'))
        writer['claimed'] = False


def extract_source(block):
    """Infer the source feed label from the record block."""
    lines = [line.strip() for line in block.splitlines() if line.strip() and not line.strip().startswith('--- RECORD')]
    first_line = lines[0] if lines else ''
    known_sources = ['SOCAN_FEED', 'PRS_UK_FEED', 'BUMA_STEMRA', 'APRA_AMCOS', 'SESAC_DIGITAL', 'ASCAP_MATCH']
    for source in known_sources:
        for line in lines:
            if source in line:
                return source

    if '[' in first_line and ']' in first_line:
        bracketed = re.search(r'\[([^\]]+)\]', first_line)
        if bracketed:
            return bracketed.group(1)

    if 'feed' in first_line.lower():
        return first_line.split()[0]

    return 'raw-text'


def extract_phone_numbers(block):
    """Extract phone-like values while filtering out IPI and UPC noise."""
    matches = []
    for match in PHONE_PATTERN.finditer(block):
        candidate = clean_text(match.group(0))
        if sum(ch.isdigit() for ch in candidate) < 10:
            continue
        if not any(char in candidate for char in ['+', '-', '(', ')', ' ']):
            continue
        matches.append(candidate)

    unique = []
    seen = set()
    for phone in matches:
        if phone not in seen:
            seen.add(phone)
            unique.append(phone)
    return unique


def extract_urls(block):
    """Extract http(s) URLs from the record block."""
    urls = []
    for match in URL_PATTERN.finditer(block):
        url = clean_text(match.group(0).rstrip('.,;'))
        if url not in urls:
            urls.append(url)
    return urls


def is_valid_email_format(email):
    """Return True only for properly formed email addresses."""
    email = clean_text(email)
    if not email or '@' not in email:
        return False

    local, domain = email.rsplit('@', 1)
    if not local or not domain:
        return False
    if local.startswith('.') or local.endswith('.') or '..' in local:
        return False
    if domain.startswith('.') or domain.endswith('.') or '..' in domain:
        return False
    if len(local) > 64 or len(domain) > 255:
        return False

    return bool(re.fullmatch(r'[A-Za-z0-9._%+-]+', local)) and bool(re.fullmatch(r'[A-Za-z0-9.-]+\.[A-Za-z]{2,}', domain))


def is_alu_email(email):
    """Return True when the address is a properly formed ALU email."""
    email = clean_text(email).lower()
    if not email or '@' not in email:
        return False

    local, domain = email.rsplit('@', 1)
    return domain in ALU_EMAIL_DOMAINS and is_valid_email_format(email)


def parse_admin_line(line):
    """Parse a single admin line from the raw-text input."""
    line = clean_text(line)
    if not line:
        return None

    line = re.sub(r'^-\s*', '', line)
    email_match = re.search(r'(?i)email:\s*([^|]+)', line)
    name_match = re.search(r'(?i)name:\s*([^|]+)', line)
    role_match = re.search(r'(?i)role:\s*([^|]+)', line)

    if email_match:
        email = clean_text(email_match.group(1))
    else:
        email_match = re.search(r'(?i)([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})', line)
        email = clean_text(email_match.group(1)) if email_match else ''

    if not email:
        return None

    return {
        'name': clean_text(name_match.group(1)) if name_match else 'Admin',
        'email': email.lower(),
        'role': clean_text(role_match.group(1)) if role_match else 'Unknown',
    }


def load_admins_from_text(text):
    """Load admin entries defined in the raw-text input."""
    admins = []
    in_admins = False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.upper() == 'ADMINS:':
            in_admins = True
            continue
        if in_admins and stripped.startswith('--- RECORD'):
            break
        if in_admins:
            admin = parse_admin_line(stripped)
            if admin:
                admins.append(admin)

    return admins


def build_admin_menu(admins):
    """Render the admin menu for login."""
    if not admins:
        return 'No admins found in the raw-text input. Enter an ALU email to continue.'

    options = ['Available admins:']
    for index, admin in enumerate(admins, start=1):
        status = 'ALU' if is_alu_email(admin['email']) else 'NON-ALU'
        options.append(f"{index}. {admin['name']} ({admin['email']}) [{status}]")
    options.append('Or enter an ALU email address to continue.')
    return '\n'.join(options)


def resolve_login_choice(choice, admins):
    """Resolve a user login selection to an approved ALU email address."""
    choice = clean_text(choice)
    if not choice:
        return None

    if choice.lower() in {'exit', 'quit', 'q'}:
        return None

    if choice.isdigit():
        index = int(choice) - 1
        if 0 <= index < len(admins):
            admin = admins[index]
            return admin['email'] if is_alu_email(admin['email']) else None
        return None

    return choice.lower() if is_alu_email(choice) else None


def authenticate_login(admins):
    """Prompt the user for an admin selection or ALU email and return the approved email."""
    print(build_admin_menu(admins))

    while True:
        login_value = input('\nSelect an admin number or enter an ALU email (or type exit): ').strip()
        if login_value.lower() in {'exit', 'quit', 'q'}:
            print('Login cancelled.')
            return None

        email = resolve_login_choice(login_value, admins)
        if email:
            print(f'Login accepted for {email}.')
            return email

        if login_value.isdigit():
            print('Access denied: the selected admin is not an ALU email address.')
        else:
            print('Access denied: only ALU email addresses are permitted.')


def parse_cli_args(argv):
    """Parse command-line arguments for login and query input."""
    if not argv:
        return None, None

    if argv[0] == '--email':
        email = clean_text(argv[1]) if len(argv) > 1 else None
        query = ' '.join(argv[2:]) if len(argv) > 2 else None
        return email, query

    return None, ' '.join(argv)


def extract_email(block):
    """Extract the first email address from the record block."""
    matches = EMAIL_PATTERN.findall(block)
    return clean_text(matches[0]) if matches else ''


def extract_credit_card_number(block):
    """Extract the first plausible credit card number from the record block."""
    for match in CREDIT_CARD_PATTERN.finditer(block):
        digits = re.sub(r'\D', '', match.group(0))
        if 13 <= len(digits) <= 19:
            return clean_text(match.group(0))
    return ''


def mask_email(email):
    """Return a masked email address that keeps the domain but hides the local part."""
    email = clean_text(email)
    if not email:
        return 'MISSING_EMAIL'
    local, separator, domain = email.partition('@')
    if not separator or not domain:
        return 'MISSING_EMAIL'
    visible = local[:1] if local else '*'
    return f'{visible}***@{domain.lower()}'


def mask_credit_card_number(card_number):
    """Return a masked card number showing only the last four digits."""
    card_number = clean_text(card_number)
    if not card_number:
        return 'MISSING_CREDIT_CARD_NUMBER'
    digits = re.sub(r'\D', '', card_number)
    if len(digits) < 13 or len(digits) > 19:
        return 'MISSING_CREDIT_CARD_NUMBER'
    return f'**** **** **** {digits[-4:]}'


def normalize_value(value, placeholder):
    """Return a normalized placeholder when the input is missing or blank."""
    if value is None:
        return placeholder
    if isinstance(value, str) and not value.strip():
        return placeholder
    return value


def normalize_record(record):
    """Normalize the parsed record so missing fields stay explicit and typed."""
    normalized = dict(record)

    # Keep missing values explicit so downstream consumers do not have to infer them.
    artist = normalize_value(normalized.get('artist'), 'MISSING_ARTIST')
    if artist == 'Unknown Artist':
        artist = 'MISSING_ARTIST'
    normalized['artist'] = artist

    work_title = normalize_value(normalized.get('work_title'), 'MISSING_WORK_TITLE')
    if work_title == 'Untitled Work':
        work_title = 'MISSING_WORK_TITLE'
    normalized['work_title'] = work_title

    publishers = normalized.get('publisher')
    if not isinstance(publishers, list) or not publishers:
        normalized['publisher'] = ['MISSING_PUBLISHER']
    else:
        normalized['publisher'] = [normalize_value(p, 'MISSING_PUBLISHER') for p in publishers]

    writers = normalized.get('writers')
    if not writers:
        normalized['writers'] = [{
            'name': 'MISSING_WRITER_NAME',
            'ipi': 'MISSING_IPI',
            'ownership_share': 0.0,
            'unclaimed_amount': 0.0,
            'claimed': False,
        }]
    else:
        normalized['writers'] = [
            {
                'name': normalize_value(writer.get('name'), 'MISSING_WRITER_NAME'),
                'ipi': normalize_value(writer.get('ipi'), 'MISSING_IPI'),
                'ownership_share': float(writer.get('ownership_share') or 0.0),
                'unclaimed_amount': float(writer.get('unclaimed_amount') or 0.0),
                'claimed': bool(writer.get('claimed', False)),
            }
            for writer in writers
        ]

    normalized['source'] = normalize_value(normalized.get('source'), 'raw-text')

    phone_numbers = normalized.get('phone_numbers')
    if not isinstance(phone_numbers, list):
        phone_numbers = []
    normalized['phone_numbers'] = [normalize_value(phone, '') for phone in phone_numbers if normalize_value(phone, '')]

    urls = normalized.get('urls')
    if not isinstance(urls, list):
        urls = []
    normalized['urls'] = [normalize_value(url, '') for url in urls if normalize_value(url, '')]

    email = normalize_value(normalized.get('email'), 'MISSING_EMAIL')
    normalized['email'] = mask_email(email) if email != 'MISSING_EMAIL' else 'MISSING_EMAIL'

    credit_card_number = normalize_value(normalized.get('credit_card_number'), 'MISSING_CREDIT_CARD_NUMBER')
    normalized['credit_card_number'] = mask_credit_card_number(credit_card_number) if credit_card_number != 'MISSING_CREDIT_CARD_NUMBER' else 'MISSING_CREDIT_CARD_NUMBER'

    normalized['amount'] = float(normalized.get('amount') or 0.0)
    return normalized


def should_skip_block(block):
    """Skip known bad or malicious rows before parsing."""
    return any(token in block for token in ['MALICIOUS', 'CORRUPTED ROW', 'SECURITY TEST', 'DATA CORRUPTED'])


def split_records(text):
    """Split the raw dump into individual record blocks."""
    records = []
    for part in re.split(r'\n--- RECORD\s+\d+', text):
        parsed = part.strip()
        if parsed:
            records.append(parsed)
    return records


def parse_records(text):
    """Parse all records from the raw text and return normalized royalty records."""
    records = []
    for block in split_records(text):
        if should_skip_block(block):
            continue

        # Keep the parser focused on relevant royalty records.
        if not re.search(r'(?i)(ARTIST|artist|track=|work_title|writers:|IPI|unclaimed|royalty|royalties)', block):
            continue

        amount = extract_amount(block)
        artist = extract_artist(block)
        title = extract_title(block)
        publishers = extract_publishers(block)
        writers = parse_writer_list(block)
        source = extract_source(block)
        phone_numbers = extract_phone_numbers(block)
        urls = extract_urls(block)
        email = extract_email(block)
        credit_card_number = extract_credit_card_number(block)

        if not writers:
            writers = [{'name': artist, 'ipi': '', 'ownership_share': 100.0, 'unclaimed_amount': amount, 'claimed': False}]

        record = {
            'artist': artist,
            'work_title': title,
            'amount': amount,
            'publisher': publishers,
            'writers': writers,
            'source': source,
            'phone_numbers': phone_numbers,
            'urls': urls,
            'email': email,
            'credit_card_number': credit_card_number,
        }

        assign_writer_amounts(record, block)
        records.append(normalize_record(record))

    return records


def search_records(records, query):
    """Return records that match the query and aggregate the summary totals."""
    query = clean_text(query)
    result = {
        'query': query,
        'records': [],
        'summary': {
            'writer_total_unclaimed': 0.0,
            'query_total_unclaimed': 0.0,
            'records_found': 0,
        },
    }

    if not query:
        return result

    search_text = query.lower()
    total = Decimal('0.00')

    for record in records:
        artist_match = search_text in clean_text(record.get('artist', '')).lower()
        matched_writer_names = []
        for writer in record['writers']:
            if writer_matches_query(writer, search_text):
                matched_writer_names.append(writer['name'])

        if not artist_match and not matched_writer_names:
            continue

        record_copy = deepcopy(record)
        matched_by = []
        if artist_match:
            matched_by.append('artist')
        if matched_writer_names:
            matched_by.append('writer')

        record_copy['matched_by'] = matched_by
        record_copy['matched_writers'] = matched_writer_names

        # Total the matched writer share when a writer match exists; otherwise use the whole record total.
        if matched_writer_names:
            total += sum(Decimal(str(writer['unclaimed_amount'])) for writer in record['writers'] if writer['name'] in matched_writer_names)
        else:
            total += Decimal(str(record['amount']))

        result['records'].append(record_copy)

    result['summary']['writer_total_unclaimed'] = to_money(total)
    result['summary']['query_total_unclaimed'] = to_money(total)
    result['summary']['records_found'] = len(result['records'])
    return result


def writer_matches_query(writer, search_text):
    """Return True when the writer name or IPI matches the search query."""
    combined = ' '.join([writer.get('name', ''), writer.get('ipi', '')]).lower()
    return search_text in combined


def load_records():
    """Load and parse the source input file."""
    if not INPUT_PATH.exists():
        raise FileNotFoundError(f'Input file not found: {INPUT_PATH}')
    return parse_records(INPUT_PATH.read_text(encoding='utf-8'))


def load_admins():
    """Load admin entries from the raw-text input file."""
    if not INPUT_PATH.exists():
        raise FileNotFoundError(f'Input file not found: {INPUT_PATH}')
    return load_admins_from_text(INPUT_PATH.read_text(encoding='utf-8'))


def load_saved_results():
    """Load persisted query history, tolerating empty or invalid files."""
    if not OUTPUT_PATH.exists() or OUTPUT_PATH.stat().st_size == 0:
        return []

    try:
        payload = json.loads(OUTPUT_PATH.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return []

    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return [payload]
    return []


def write_result(result):
    """Append a query result to the saved JSON output file."""
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    saved_results = load_saved_results()
    saved_results.append(result)
    OUTPUT_PATH.write_text(json.dumps(saved_results, indent=2, ensure_ascii=False), encoding='utf-8')


def run_query(query, accessed_by=None):
    """Load records, run the search, persist the result, and print it."""
    records = load_records()
    result = search_records(records, query)
    result['accessed_by'] = mask_email(accessed_by)
    result['accessed_at'] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    write_result(result)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def main():
    """Run the CLI either with a positional query or an interactive prompt."""
    admins = load_admins()

    if len(sys.argv) > 1:
        login_email, query = parse_cli_args(sys.argv[1:])

        if login_email and not is_alu_email(login_email):
            print('Access denied: only ALU email addresses are permitted.')
            return

        if not login_email:
            login_email = authenticate_login(admins)
            if login_email is None:
                return

        if not query:
            query = input('\nEnter search query (or type exit): ').strip()

        if query.lower() in {'exit', 'quit', 'q'}:
            return
        if not query:
            print('Please enter a search query.')
            return

        run_query(query, login_email)
        return

    login_email = authenticate_login(admins)
    if login_email is None:
        return

    while True:
        query = input('\nEnter search query (or type exit): ').strip()
        if query.lower() in {'exit', 'quit', 'q'}:
            break
        if not query:
            print('Please enter a search query.')
            continue
        run_query(query, login_email)


if __name__ == '__main__':
    main()
