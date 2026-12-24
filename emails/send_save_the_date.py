#!/usr/bin/env python3
"""Send the Save the Date email to everyone in guest-list.csv from a Gmail account (or iCloud with --provider icloud).

Each guest gets their own email in their language (EN, ES, IT, FR or FA), addressed with their first name.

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
import html
import os
import re
import smtplib
import ssl
import sys
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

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
SENDER_NAME = 'Angela & Michael'
LOG_PATH = os.path.join(HERE, 'sent-log.csv')

# Greeting with a first name, and the neutral one used when a guest has no first name in the list.
GREETING = {
    'en': ('Dear {{First Name}},', 'Dear friends,'),
    'es': ('Hola, {{First Name}}:', '¡Hola!'),
    'it': ('Ciao {{First Name}},', 'Ciao!'),
    'fr': ('Bonjour {{First Name}},', 'Bonjour à tous,'),
    'fa': ('{{First Name}} عزیز،', 'دوستان عزیز،'),
}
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


def load_guests(path):
    """Returns (guests, problems). Excel-saved CSVs (with a byte-order mark) are fine."""
    guests, problems, seen = [], [], set()
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        need = {'First Name', 'Email Address', 'Language'}
        missing = need - set(reader.fieldnames or [])
        if missing:
            sys.exit('guest-list.csv is missing column(s): %s' % ', '.join(sorted(missing)))
        for line, row in enumerate(reader, start=2):
            name = (row.get('First Name') or '').strip()
            email = (row.get('Email Address') or '').strip()
            lang = LANGS.get((row.get('Language') or '').strip().lower())
            if not email and not name:
                continue
            if not EMAIL_RE.match(email):
                problems.append('row %d: "%s" is not a valid email address' % (line, email))
                continue
            if lang is None:
                problems.append('row %d: language "%s" should be EN, ES, IT, FR or FA' % (line, row.get('Language')))
                continue
            if email.lower() in seen:
                problems.append('row %d: %s appears more than once (only the first is used)' % (line, email))
                continue
            seen.add(email.lower())
            guests.append({'name': name, 'email': email, 'lang': lang})
    return guests, problems


def already_sent():
    if not os.path.exists(LOG_PATH):
        return set()
    with open(LOG_PATH, encoding='utf-8', newline='') as f:
        return {row['email'].lower() for row in csv.DictReader(f)}


def log_sent(guest):
    new = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, 'a', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        if new:
            w.writerow(['email', 'first_name', 'language', 'sent_at'])
        w.writerow([guest['email'], guest['name'], guest['lang'].upper(), datetime.now().isoformat(timespec='seconds')])


def build_message(guest, templates, sender):
    subject, body = templates[guest['lang']]
    named, neutral = GREETING[guest['lang']]
    if guest['name']:
        greeting_text = named.replace('{{First Name}}', guest['name'])
        body = body.replace('{{First Name}}', html.escape(guest['name']))
    else:
        greeting_text = neutral
        assert named in body, 'greeting not found in %s template' % guest['lang']
        body = body.replace(named, html.escape(neutral))
    msg = EmailMessage()
    msg['From'] = formataddr((SENDER_NAME, sender))
    msg['To'] = formataddr((guest['name'], guest['email'])) if guest['name'] else guest['email']
    msg['Subject'] = subject
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=sender.split('@')[1])
    msg.set_content(TEXT[guest['lang']].format(greeting=greeting_text))
    msg.add_alternative(body, subtype='html')
    return msg


def main():
    ap = argparse.ArgumentParser(description='Send the Save the Date email from Gmail (or iCloud).')
    ap.add_argument('--guests', default=os.path.join(HERE, 'guest-list.csv'), help='CSV with First Name, Email Address, Language')
    ap.add_argument('--provider', choices=sorted(PROVIDERS), default='gmail', help='account to send from (default: gmail)')
    ap.add_argument('--from', dest='sender', default=os.environ.get('SEND_FROM'),
                    help='the address guests see the email from (or set SEND_FROM)')
    ap.add_argument('--login', default=os.environ.get('SEND_LOGIN'),
                    help='the account to sign in as, if different from --from (default: same as --from)')
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--send', action='store_true', help='actually send to the guest list')
    mode.add_argument('--test', metavar='ADDRESS', help='send one email per language to ADDRESS only')
    ap.add_argument('--delay', type=float, default=5, help='seconds between emails (default 5, stays well inside sending limits)')
    args = ap.parse_args()

    templates = load_templates()
    guests, problems = load_guests(args.guests)
    for p in problems:
        print('  ! ' + p)

    if args.test:
        recipients = [{'name': 'Test', 'email': args.test, 'lang': lang} for lang in TEXT]
    else:
        done = already_sent()
        recipients = [g for g in guests if g['email'].lower() not in done]
        skipped = len(guests) - len(recipients)
        counts = {l: sum(g['lang'] == l for g in recipients) for l in TEXT}
        summary = ', '.join('%d %s' % (counts[l], LANG_NAMES[l]) for l in TEXT if counts[l])
        print('%d guest(s) to email%s%s' % (len(recipients), ': ' + summary if summary else '',
                                           ' (%d already sent, skipped)' % skipped if skipped else ''))
        for g in recipients:
            print('  %-2s  %-24s %s' % (g['lang'].upper(), g['name'] or '(no first name)', g['email']))
        if not args.send:
            print('\nDry run only: nothing was sent. Use --from you@gmail.com --test you@gmail.com to try it, then --send.')
            return

    if not recipients:
        print('Nothing to send.')
        return
    if not args.sender:
        sys.exit('Add --from you@gmail.com (the address to send from).')
    if args.send:
        mins = len(recipients) * args.delay / 60
        answer = input('\nSend %d email(s) from %s now (about %.0f min)? Type "send" to confirm: '
                       % (len(recipients), args.sender, max(1, mins)))
        if answer.strip().lower() != 'send':
            print('Cancelled; nothing was sent.')
            return

    provider = PROVIDERS[args.provider]
    login = args.login or args.sender
    password = ask_password(provider['password'])
    sent = 0
    with smtplib.SMTP(provider['host'], provider['port'], timeout=60) as smtp:
        smtp.starttls(context=secure_context())
        try:
            smtp.login(login, password)
        except smtplib.SMTPAuthenticationError:
            sys.exit(provider['help'] % {'login': login})
        for i, guest in enumerate(recipients, start=1):
            try:
                smtp.send_message(build_message(guest, templates, args.sender))
            except smtplib.SMTPException as e:
                print('  x %s: %s (stopping; run again to resume from here)' % (guest['email'], e))
                break
            sent += 1
            if not args.test:
                log_sent(guest)
            print('  ✓ %d/%d  %s  %s' % (i, len(recipients), guest['lang'].upper(), guest['email']))
            if i < len(recipients):
                time.sleep(args.delay)
    print('\nSent %d of %d.%s' % (sent, len(recipients), '' if args.test else ' Log: ' + LOG_PATH))


if __name__ == '__main__':
    main()
