#!/usr/bin/env python3
"""Send the Save the Date email to everyone in email-list.csv from a Gmail account (or iCloud with --provider icloud).

Each row of the list gets one email in its language (EN, ES, IT, FR or FA), greeting everyone named in the row.
Columns: Full Name 1, Full Name 2, Email, Email 2 (Optional), Language. Full Name 2 and Email 2 may be blank;
when both emails are given, the one email goes to both addresses.

  python3 send_save_the_date.py                                              # dry run: sends nothing
  python3 send_save_the_date.py --from you@gmail.com --test you@gmail.com    # one email per language, to you
  python3 send_save_the_date.py --from you@gmail.com --send                  # the whole guest list

Sign-in uses an app password, never your account password: for Gmail, turn on 2-Step Verification and make one
at myaccount.google.com/apppasswords. The script asks for it, or reads APP_PASSWORD if set.
Already-sent guests are recorded in sent-log.csv and skipped on later runs, so a stopped run can be resumed.
"""
import argparse
import csv
import getpass
import hashlib
import html
import imaplib
import os
import re
import smtplib
import ssl
import sys
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, formatdate, make_msgid

HERE = os.path.dirname(os.path.abspath(__file__))
# Sending servers (both use STARTTLS on port 587) and what to check when sign-in is refused.
PROVIDERS = {
    'gmail': {
        'name': 'Gmail', 'host': 'smtp.gmail.com', 'port': 587,
        'password': 'Gmail app password',
        'help': '''
Gmail didn't accept the sign-in for %(login)s, so nothing was sent. Check:
  1. The password is a Google app password (16 letters, shown as abcd efgh ijkl mnop), made at
     myaccount.google.com/apppasswords. Your Google account password won't work.
  2. 2-Step Verification is on for this Google account (app passwords only exist when it is):
     myaccount.google.com/signinoptions/two-step-verification
  3. --from is this Gmail address, or an address added under Gmail Settings > Accounts > "Send mail as".
  4. If it still fails, delete the app password and make a fresh one.
''',
    },
    'icloud': {
        'name': 'iCloud', 'host': 'smtp.mail.me.com', 'port': 587,
        'imap': 'imap.mail.me.com',   # iCloud doesn't keep copies of what we send, so we save them (Gmail does)
        'password': 'iCloud app-specific password',
        'help': '''
iCloud didn't accept the sign-in for %(login)s, so nothing was sent. Check:
  1. The password is an app-specific password (looks like abcd-efgh-ijkl-mnop), made at
     appleid.apple.com > Sign-In and Security > App-Specific Passwords. Your Apple Account password won't work.
  2. %(login)s is your main iCloud Mail address. If it's an alias, sign in with the main one and keep sending
     from the alias:  --login main@icloud.com --from %(login)s
     (Find it on iPhone: Settings > [your name] > iCloud > iCloud Mail.)
  3. If it still fails, make a fresh app-specific password; they can be revoked and replaced any time.
''',
    },
}
SENDER_NAME = 'Angela Zavaleta Bernuy & Michael Liut'
LOG_PATH = os.path.join(HERE, 'sent-log.csv')

# Greeting with the guests' names (they replace {{First Name}}), and the neutral one used when a row has no names.
GREETING = {
    'en': ('Dear {{First Name}},', 'Dear friends,'),
    'es': ('Hola, {{First Name}}:', '¡Hola!'),
    'it': ('Ciao {{First Name}},', 'Ciao!'),
    'fr': ('Bonjour {{First Name}},', 'Bonjour à tous,'),
    'fa': ('{{First Name}} عزیز،', 'دوستان عزیز،'),
}
# The word joining two names: "Sam Lee & Alex Kim", "Ana Ruiz y Luis Paz", ...
AND = {'en': '&', 'es': 'y', 'it': 'e', 'fr': 'et', 'fa': 'و'}
# Plain-text versions, shown by email apps that don't display HTML (and they help with spam filters).
TEXT = {
    'en': ('{greeting}\n\n'
           'We would love for you to save the date for our wedding on Friday, June 11, 2027, in Ontario, Canada.\n\n'
           'Visit our website: https://angelaandmichael.com/\n\n'
           'Formal invitation to follow.\n\n'
           'With love,\nAngela & Michael\n'),
    'es': ('{greeting}\n\n'
           'Nos encantaría que reserven la fecha de nuestra boda: viernes 11 de junio de 2027, en Ontario, Canadá.\n\n'
           'Visiten nuestra página: https://angelaandmichael.com/es\n\n'
           'La invitación formal llegará pronto.\n\n'
           'Con cariño,\nAngela y Michael\n'),
    'it': ('{greeting}\n\n'
           'Segnate la data del nostro matrimonio: venerdì 11 giugno 2027, in Ontario, Canada.\n\n'
           'Visitate il nostro sito: https://angelaandmichael.com/it\n\n'
           'Seguirà l’invito ufficiale.\n\n'
           'Con affetto,\nAngela e Michael\n'),
    'fr': ('{greeting}\n\n'
           'Nous serions ravis que vous reteniez la date de notre mariage : vendredi 11 juin 2027, en Ontario, au Canada.\n\n'
           'Visitez notre site : https://angelaandmichael.com/fr\n\n'
           'Invitation officielle à suivre.\n\n'
           'Avec amour,\nAngela et Michael\n'),
    # Farsi reads right to left; ‌ is the zero-width non-joiner Persian spelling needs.
    'fa': ('{greeting}\n\n'
           'خوشحال می‌شویم تاریخ عروسی ما را به خاطر بسپارید: جمعه ۱۱ ژوئن ۲۰۲۷، در انتاریو، کانادا.\n\n'
           'وب‌سایت ما: https://angelaandmichael.com/fa\n\n'
           'دعوت‌نامهٔ رسمی به‌زودی ارسال می‌شود.\n\n'
           'با عشق،\nآنجلا و مایکل\n'),
}
LANG_NAMES = {'en': 'English', 'es': 'Spanish', 'it': 'Italian', 'fr': 'French', 'fa': 'Farsi'}
LANGS = {'en': 'en', 'english': 'en', 'es': 'es', 'spanish': 'es', 'español': 'es', 'espanol': 'es',
         'it': 'it', 'italian': 'it', 'italiano': 'it', 'fr': 'fr', 'french': 'fr', 'français': 'fr', 'francais': 'fr',
         'fa': 'fa', 'farsi': 'fa', 'persian': 'fa', 'فارسی': 'fa', '': 'en'}
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
EMAIL_TYPO_RE = re.compile(r'\.(con|cmo|ocm|comm|vom|xom)$', re.I)   # endings that are never real
NO_ONE = {'x'}                                                      # "X" in a name column means nobody


def secure_context():
    """A verifying TLS context. Python from python.org ships without trusted root certificates, so if none are
    loaded, use certifi's bundle when it's installed, otherwise the root certificates built into macOS."""
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats()['x509_ca']:
        return ctx
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
        return ctx
    except ImportError:
        pass
    import subprocess
    pem = subprocess.run(['security', 'find-certificate', '-a', '-p',
                          '/System/Library/Keychains/SystemRootCertificates.keychain'],
                         capture_output=True, text=True).stdout
    if pem:
        ctx.load_verify_locations(cadata=pem)
        return ctx
    sys.exit('Python has no trusted certificates. Run: open "/Applications/Python %d.%d/Install Certificates.command"'
             % sys.version_info[:2])


def ask_password(label):
    """Reads APP_PASSWORD or asks for it; spaces from copy-paste are removed and an empty paste re-asks."""
    password = os.environ.get('APP_PASSWORD', '')
    while not password.strip():
        password = getpass.getpass('%s (typing is hidden): ' % label)
        if not password.strip():
            print('  Nothing was entered; paste the password and press Return.')
    return re.sub(r'\s+', '', password)


def load_templates():
    """Reads the three HTML emails; each one's <title> is its subject line."""
    templates = {}
    for lang in TEXT:
        path = os.path.join(HERE, 'save-the-date-email-%s.html' % lang)
        with open(path, encoding='utf-8') as f:
            body = f.read()
        subject = html.unescape(re.search(r'<title>(.*?)</title>', body, re.S).group(1).strip())
        templates[lang] = (subject, body)
    return templates


def join_names(names, lang):
    """Everyone in the row as one phrase, e.g. "Sam Lee & Alex Kim"; '' if the row has no names."""
    word = AND[lang]
    # Spanish "y" becomes "e" before an "i" sound (Ana e Isabel), but not before "hie-"/"ia-"/"io-".
    if lang == 'es' and len(names) == 2 and re.match(r'h?[ií](?![aeo])', names[1], re.I):
        word = 'e'
    return (' %s ' % word).join(names)


def column(header):
    """Header names are matched ignoring case, extra spaces and "(Optional)"."""
    return ' '.join(re.sub(r'\(optional\)', '', header or '', flags=re.I).lower().split())


def load_guests(path):
    """Returns (guests, problems), one guest entry per row. Excel-saved CSVs (with a byte-order mark) are fine."""
    whatsapp = []   # rows marked INVITE BY WHATSAPP: never emailed, listed once as a reminder
    guests, problems = [], []
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, skipinitialspace=True)
        reader.fieldnames = [column(h) for h in reader.fieldnames or []]
        need = ['full name 1', 'full name 2', 'email', 'email 2', 'language']
        missing = [n for n in need if n not in reader.fieldnames]
        if missing:
            sys.exit('%s is missing column(s): %s' % (os.path.basename(path), ', '.join(missing)))
        for row in reader:
            line = reader.line_num
            name1, name2, email1, email2, language = (' '.join((row[n] or '').split()) for n in need)
            if not (name1 or name2 or email1 or email2):
                continue
            if None in row:
                problems.append('row %d: too many columns; put quotes around any name containing a comma (row skipped)' % line)
                continue
            name1, name2 = ('' if n.lower() in NO_ONE else n for n in (name1, name2))
            if 'whatsapp' in (email1 + email2).lower() and '@' not in email1 + email2:
                whatsapp.append(' & '.join(n for n in (name1, name2) if n))
                continue
            misplaced = ' '.join((row.get('name') or '').split())
            if not language and misplaced and misplaced.lower() in LANGS:   # a comma is missing before Language
                language = misplaced
                problems.append('row %d: one comma short, so "%s" is in the Name column; using it as the language'
                                % (line, language))
            if not language:
                problems.append('row %d: language is blank; using English' % line)
            lang = LANGS.get(language.lower())
            if lang is None:
                problems.append('row %d: language "%s" should be English, Spanish, Italian, French or Farsi (row skipped)'
                                % (line, language))
                continue
            names = [n for n in (name1, name2) if n]
            to = []   # (name shown next to the address, address)
            for name, email in ((name1, email1), (name2, email2)):
                if not email:
                    continue
                if not EMAIL_RE.match(email) or EMAIL_TYPO_RE.search(email):
                    problems.append('row %d: "%s" is not a valid email address; check for a typo (not used)' % (line, email))
                elif email.lower() not in [e.lower() for _, e in to]:   # the same address twice in one row counts once
                    to.append((name, email))
            if not to:
                problems.append('row %d: no usable email for %s (row skipped)' % (line, ' & '.join(names) or 'this row'))
                continue
            if not (email1 and email2):   # one shared address: show everyone's name on it
                to = [(join_names(names, lang), to[0][1])]
            guests.append({'names': names, 'to': to, 'lang': lang, 'row': line})
    if whatsapp:
        problems.append('%d row(s) to invite by WhatsApp, not emailed: %s' % (len(whatsapp), '; '.join(whatsapp)))
    return guests, problems


def already_sent():
    """From the log: {address: {(language, names), ...}} for every email sent to it."""
    done = {}
    if os.path.exists(LOG_PATH):
        with open(LOG_PATH, encoding='utf-8', newline='') as f:
            for row in csv.DictReader(f):
                done.setdefault(row['email'].lower(), set()).add((row['language'].lower(), row['names']))
    return done


def as_logged(guest):
    return guest['lang'], join_names(guest['names'], guest['lang'])


def repeated_addresses(guests, done):
    """Addresses that would get more than one email, counting earlier runs: listed twice, in several languages, or
    already sent under other names. Returns [(addresses, rows to send, what was sent before)]; a couple's addresses
    share one entry. (An identical email that was already sent has been dropped before this.)"""
    pending = {}
    for g in guests:
        for _, email in g['to']:
            pending.setdefault(email.lower(), []).append(g)
    groups = {}
    for email, rows in pending.items():
        before = done.get(email, set())
        if len(rows) + len(before) > 1:
            key = (tuple(g['row'] for g in rows), frozenset(before))
            groups.setdefault(key, ([], rows, before))[0].append(email)
    return list(groups.values())


def show_repeat(addresses, rows, before):
    print('\nSAME ADDRESS MORE THAN ONCE: %s' % ', '.join(addresses))
    for lang, names in sorted(before):
        print('  Already sent: %s, %s' % (LANG_NAMES.get(lang, lang), names or '(no name)'))
    for n, g in enumerate(rows, start=1):
        print('  %d. To send: %s, %s (row %d)' % (n, LANG_NAMES[g['lang']], as_logged(g)[1] or '(no name)', g['row']))


def choose_rows(addresses, rows, before):
    """Asks which of these rows to send; the addresses are taken off the rows that aren't chosen."""
    show_repeat(addresses, rows, before)
    while True:
        answer = input('Which should be sent? Type "all", "none", or number(s) such as 1 or 1,3: ').strip().lower()
        picks = re.split(r'[\s,]+', answer)
        if answer == 'all':
            chosen = rows
        elif answer == 'none':
            chosen = []
        elif all(re.fullmatch(r'[0-9]+', x) and 1 <= int(x) <= len(rows) for x in picks):
            chosen = [rows[int(x) - 1] for x in picks]
        else:
            print('  Please type "all", "none", or number(s) from 1 to %d.' % len(rows))
            continue
        break
    for g in rows:
        if not any(g is c for c in chosen):
            g['to'] = [(name, email) for name, email in g['to'] if email.lower() not in addresses]


def log_sent(guest, refused):
    """One log line per address, so an address that was refused is tried again next time."""
    new = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, 'a', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        if new:
            w.writerow(['email', 'names', 'language', 'sent_at'])
        for _, email in guest['to']:
            if email not in refused:
                w.writerow([email, join_names(guest['names'], guest['lang']), guest['lang'].upper(),
                            datetime.now().isoformat(timespec='seconds')])


def build_message(guest, templates, sender, reply_to=None):
    subject, body = templates[guest['lang']]
    named, neutral = GREETING[guest['lang']]
    names = join_names(guest['names'], guest['lang'])
    if names:
        assert '{{First Name}}' in body, 'name placeholder not found in %s template' % guest['lang']
        greeting_text = named.replace('{{First Name}}', names)
        body = body.replace('{{First Name}}', html.escape(names))
    else:
        greeting_text = neutral
        assert named in body, 'greeting not found in %s template' % guest['lang']
        body = body.replace(named, html.escape(neutral))
    msg = EmailMessage()
    msg['From'] = formataddr((SENDER_NAME, sender))
    msg['To'] = ', '.join(formataddr(pair) for pair in guest['to'])
    if reply_to:
        msg['Reply-To'] = formataddr((SENDER_NAME, reply_to))
    msg['Subject'] = subject
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=sender.split('@')[1])
    msg.set_content(TEXT[guest['lang']].format(greeting=greeting_text))
    msg.add_alternative(body, subtype='html')
    return msg


class SentFolder:
    """Saves copies of sent emails in the account's Sent folder, so they show up in Mail on every device."""

    def __init__(self, host, login, password):
        self.host, self.login, self.password = host, login, password
        self.connect()

    def connect(self):
        self.imap = imaplib.IMAP4_SSL(self.host, 993, ssl_context=secure_context(), timeout=60)
        try:
            self.imap.login(self.login, self.password)
        except imaplib.IMAP4.error:   # iCloud sometimes wants only the part before the @
            self.imap.login(self.login.split('@')[0], self.password)
        self.folder = '"Sent Messages"'
        for line in self.imap.list()[1]:
            m = re.match(rb'\((.*?)\) (?:"[^"]*"|NIL) (.+)$', line if isinstance(line, bytes) else b'')
            if m and b'\\sent' in m.group(1).lower().split():
                name = m.group(2).decode('ascii').strip()
                self.folder = name if name.startswith('"') else '"%s"' % name
        if self.imap.select(self.folder, readonly=True)[0] != 'OK':
            raise imaplib.IMAP4.error('no Sent folder found')

    def save(self, msg, when):
        copy = msg.as_bytes(policy=msg.policy.clone(linesep='\r\n'))
        date = imaplib.Time2Internaldate(when.timestamp())
        if self.imap.append(self.folder, '(\\Seen)', date, copy)[0] != 'OK':
            raise imaplib.IMAP4.error('the copy was not accepted')

    def has(self, message_id):
        status, data = self.imap.search(None, 'HEADER', 'Message-ID', '"%s"' % message_id)
        if status != 'OK':
            raise imaplib.IMAP4.error('could not search the Sent folder')
        return bool(data and data[0])

    def close(self):
        try:
            self.imap.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


def save_copy(sent_folder, msg):
    """Saves one copy, reconnecting once if needed. Never stops the sending: the email itself has already gone."""
    for attempt in (1, 2):
        try:
            sent_folder.save(msg, datetime.now())
            return
        except (imaplib.IMAP4.error, OSError) as e:
            problem = e
            if attempt == 1:
                try:
                    sent_folder.connect()
                except (imaplib.IMAP4.error, OSError) as e2:
                    problem = e2
                    break
    print('    ! the email was sent, but no copy was saved in the Sent folder (%s)' % problem, flush=True)


def copy_past_emails(args, templates):
    """Rebuilds emails from the log and saves them in the Sent folder. Emails nobody; safe to run again."""
    provider = PROVIDERS[args.provider]
    if 'imap' not in provider:
        sys.exit('%s already keeps copies of what it sends. For iCloud, add --provider icloud.' % provider['name'])
    if not args.sender:
        sys.exit('Add --from you@icloud.com (the address the emails were sent from).')
    try:
        since = datetime.fromisoformat(args.since) if args.since else datetime.min
        until = datetime.fromisoformat(args.until) if args.until else datetime.max
    except ValueError:
        sys.exit('--since and --until should look like "2026-12-23 22:00".')
    if not os.path.exists(LOG_PATH):
        sys.exit('There is no sent-log.csv here, so there is nothing to copy.')
    emails = {}   # a couple's two log lines share names, language and time: that was one email
    with open(LOG_PATH, encoding='utf-8', newline='') as f:
        for row in csv.DictReader(f):
            if since <= datetime.fromisoformat(row['sent_at']) < until:
                emails.setdefault((row['sent_at'], row['language'].lower(), row['names']), []).append(row['email'])
    if not emails:
        print('No emails in the log for that time.')
        return
    print('%d past email(s) to copy into the Sent folder of %s, from %s to %s. Nobody will be emailed.' % (
        len(emails), args.sender, min(emails)[0].replace('T', ' '), max(emails)[0].replace('T', ' ')))
    if input('Type "copy" to confirm: ').strip().lower() != 'copy':
        print('Cancelled; nothing was copied.')
        return
    login = args.login or args.sender
    password = ask_password(provider['password'])
    copied = present = 0
    folder = None
    try:
        folder = SentFolder(provider['imap'], login, password)
        for n, ((sent_at, lang, names), addresses) in enumerate(sorted(emails.items()), start=1):
            when = datetime.fromisoformat(sent_at).astimezone()
            guest = {'names': [names] if names else [], 'to': [('', a) for a in addresses], 'lang': lang}
            msg = build_message(guest, templates, args.sender, args.reply_to)
            key = '|'.join([sent_at, lang, names] + addresses)
            message_id = '<copy-%s@%s>' % (hashlib.sha256(key.encode()).hexdigest()[:32], args.sender.split('@')[1])
            msg.replace_header('Date', format_datetime(when))
            msg.replace_header('Message-ID', message_id)
            if folder.has(message_id):
                present += 1
                continue
            folder.save(msg, when)
            copied += 1
            print('  ✓ %d/%d  %s  %s' % (n, len(emails), names or '(no name)', ', '.join(addresses)), flush=True)
    except (imaplib.IMAP4.error, OSError) as e:
        print('  x Stopped: %s. Run the same command again to carry on.' % e)
    except KeyboardInterrupt:
        print('\n  Stopped. Run the same command again to carry on.')
    if folder:
        folder.close()
    print('Copied %d; %d were already there.' % (copied, present))


def minutes_left(emails, delay):
    """Rough time to send this many emails: the pause plus about a second each to send."""
    return max(1, round(emails * (delay + 1) / 60))


class Report:
    """The on-screen report: one line per email as it goes out, then a summary."""

    def __init__(self, total, delay):
        self.total, self.delay = total, delay
        self.done = 0                 # rows attempted
        self.sent = dict.fromkeys(TEXT, 0)
        self.refused = []             # (names, address, reason)
        self.stopped = None

    def add(self, guest, refused):
        self.done += 1
        names = join_names(guest['names'], guest['lang']) or '(no name)'
        ok = [email for _, email in guest['to'] if email not in refused]
        if ok:
            self.sent[guest['lang']] += 1
        left = self.total - self.done
        print('%s [%*d/%d %3d%%]  %s  %-7s  %s  <%s>%s' % (
            '✓' if ok else 'x', len(str(self.total)), self.done, self.total, 100 * self.done // self.total,
            datetime.now().strftime('%H:%M:%S'), LANG_NAMES[guest['lang']], names,
            ', '.join(ok) or 'not sent', '  ~%d min left' % minutes_left(left, self.delay) if left else ''), flush=True)
        for email, (code, reason) in refused.items():
            reason = reason.decode('utf-8', 'replace') if isinstance(reason, bytes) else str(reason)
            self.refused.append((names, email, '%s %s' % (code, ' '.join(reason.split()))))
            print('    ! refused: %s (%s)' % self.refused[-1][1:], flush=True)

    def finish(self, log_path):
        print('\n' + '=' * 60)
        if self.stopped:
            print('STOPPED EARLY: %s' % self.stopped)
        print('Emails sent:  %d of %d' % (sum(self.sent.values()), self.total))
        for lang, count in self.sent.items():
            if count:
                print('  %-8s %d' % (LANG_NAMES[lang], count))
        if self.refused:
            print('Refused addresses (fix them in the list, then run again): %d' % len(self.refused))
            for names, email, reason in self.refused:
                print('  %s <%s>: %s' % (names, email, reason))
        if self.done < self.total:
            print('Not attempted: %d. Run the same command again to carry on from here.' % (self.total - self.done))
        if log_path:
            print('Log: ' + log_path)
        print('=' * 60)


def main():
    ap = argparse.ArgumentParser(description='Send the Save the Date email from Gmail (or iCloud).')
    ap.add_argument('--guests', default=os.path.join(HERE, 'email-list.csv'),
                    help='CSV with Full Name 1, Full Name 2, Email, Email 2 (Optional), Language')
    ap.add_argument('--provider', choices=sorted(PROVIDERS), default='gmail', help='account to send from (default: gmail)')
    ap.add_argument('--from', dest='sender', default=os.environ.get('SEND_FROM'),
                    help='the address guests see the email from (or set SEND_FROM)')
    ap.add_argument('--login', default=os.environ.get('SEND_LOGIN'),
                    help='the account to sign in as, if different from --from (default: same as --from)')
    ap.add_argument('--reply-to', default=os.environ.get('SEND_REPLY_TO'),
                    help='where replies go, if different from --from (or set SEND_REPLY_TO)')
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--send', action='store_true', help='actually send to the guest list')
    mode.add_argument('--test', metavar='ADDRESS', help='send one email per language to ADDRESS only')
    mode.add_argument('--copy-to-sent', action='store_true',
                      help='email nobody; save copies of already-sent emails (from the log) in the iCloud Sent folder')
    ap.add_argument('--since', metavar='TIME', help='with --copy-to-sent: only emails sent at or after this')
    ap.add_argument('--until', metavar='TIME', help='with --copy-to-sent: only emails sent before this, e.g. "2026-12-23 22:00"')
    ap.add_argument('--delay', type=float, default=5, help='seconds between emails (default 5, stays well inside sending limits)')
    args = ap.parse_args()

    templates = load_templates()
    if args.copy_to_sent:
        copy_past_emails(args, templates)
        return
    if args.test:
        recipients = [{'names': ['Test Guest', 'Second Guest'], 'to': [('', args.test)], 'lang': lang} for lang in TEXT]
    else:
        guests, problems = load_guests(args.guests)
        if problems:
            print('CHECK THESE (%d):' % len(problems))
            for p in problems:
                print('  ! ' + p)
            print()
        done = already_sent()
        recipients = []
        for g in guests:
            to = [(name, email) for name, email in g['to'] if as_logged(g) not in done.get(email.lower(), ())]
            if to:
                recipients.append(dict(g, to=to))
        skipped = len(guests) - len(recipients)
        for addresses, rows, before in repeated_addresses(recipients, done):
            if args.send:
                choose_rows(addresses, rows, before)
            else:
                show_repeat(addresses, rows, before)
                print('  You will be asked about this when you send.\n')
        recipients = [g for g in recipients if g['to']]
        if args.send:
            print()
        counts = {l: sum(g['lang'] == l for g in recipients) for l in TEXT}
        summary = ', '.join('%d %s' % (counts[l], LANG_NAMES[l]) for l in TEXT if counts[l])
        print('%d email(s) to send%s%s' % (len(recipients), ': ' + summary if summary else '',
                                           ' (%d already sent, skipped)' % skipped if skipped else ''))
        for g in recipients:
            print('  %-2s  %-40s %s' % (g['lang'].upper(), join_names(g['names'], g['lang']) or '(no name)',
                                        ', '.join(email for _, email in g['to'])))
        if not args.send:
            print('\nDry run only: nothing was sent. Use --from you@gmail.com --test you@gmail.com to try it, then --send.')
            return

    if not recipients:
        print('Nothing to send.')
        return
    if not args.sender:
        sys.exit('Add --from you@gmail.com (the address to send from).')
    if args.reply_to and not EMAIL_RE.match(args.reply_to):
        sys.exit('--reply-to "%s" is not a valid email address.' % args.reply_to)
    print('\nFrom:       %s <%s>, via %s' % (SENDER_NAME, args.sender, PROVIDERS[args.provider]['name']))
    print('Replies to: %s' % (args.reply_to or args.sender))
    if args.send:
        answer = input('\nSend %d email(s) from %s now (about %d min)? Type "send" to confirm: '
                       % (len(recipients), args.sender, minutes_left(len(recipients), args.delay)))
        if answer.strip().lower() != 'send':
            print('Cancelled; nothing was sent.')
            return

    provider = PROVIDERS[args.provider]
    login = args.login or args.sender
    password = ask_password(provider['password'])
    report = Report(len(recipients), args.delay)
    with smtplib.SMTP(provider['host'], provider['port'], timeout=60) as smtp:
        smtp.starttls(context=secure_context())
        try:
            smtp.login(login, password)
        except smtplib.SMTPAuthenticationError:
            sys.exit(provider['help'] % {'login': login})
        sent_folder = None
        if 'imap' in provider:
            try:
                sent_folder = SentFolder(provider['imap'], login, password)
            except (imaplib.IMAP4.error, OSError) as e:
                print('\n! Could not open the Sent folder (%s).' % e)
                if input('Type "yes" to send without saving copies: ').strip().lower() != 'yes':
                    print('Cancelled; nothing was sent.')
                    return
        print('\nSigned in to %s. Sending; press Control-C to stop.\n' % provider['name'])
        try:
            for i, guest in enumerate(recipients, start=1):
                msg = build_message(guest, templates, args.sender, args.reply_to)
                try:
                    refused = smtp.send_message(msg)
                except smtplib.SMTPRecipientsRefused as e:   # only this row's addresses are bad, so carry on
                    refused = e.recipients
                except (smtplib.SMTPException, OSError) as e:
                    report.stopped = str(e) or type(e).__name__
                    break
                if not args.test:
                    log_sent(guest, refused)
                report.add(guest, refused)
                if sent_folder and len(refused) < len(guest['to']):
                    save_copy(sent_folder, msg)
                if i < len(recipients):
                    time.sleep(args.delay)
        except KeyboardInterrupt:
            report.stopped = 'you pressed Control-C'
        report.finish(None if args.test else LOG_PATH)
        if sent_folder:
            sent_folder.close()


if __name__ == '__main__':
    main()
