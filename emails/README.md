# Sending the Save the Date

Everything here sends one personal email per guest-list row from your Gmail account, in that row's language.

| File | What it is |
|---|---|
| `email-list.csv` | Your guest list: `Full Name 1`, `Full Name 2`, `Email`, `Email 2 (Optional)`, `Language` (English, Spanish, Italian, French or Farsi; blank uses English, with a warning). Other columns are ignored |
| `save-the-date-email-en.html` / `-es` / `-it` / `-fr` / `-fa` | The emails. The card image links to `angelaandmichael.com`, `/es`, `/it`, `/fr` or `/fa` |
| `send_save_the_date.py` | Sends them. Needs only the Python that comes with macOS |
| `sent-log.csv` | Created as emails go out; anyone listed here is skipped next time |

## Before you send

1. **Turn on 2-Step Verification** for the Google account you're sending from (myaccount.google.com/signinoptions/two-step-verification). Google only offers app passwords once this is on.
2. **Make an app password** at myaccount.google.com/apppasswords. Name it "Save the Date". Google shows 16 letters like `abcd efgh ijkl mnop`; copy them. It is not your Google password, and you can delete it afterwards.
3. **Fill in `email-list.csv`.** You can edit it in Numbers, Excel or Google Sheets; save or download as CSV (in Excel, choose "CSV UTF-8" so accents and Farsi survive). `Full Name 2` can be blank or `X` for nobody; `Email 2 (Optional)` can be blank. "Wife", "Husband", "Esposa" and "Esposo" are used as typed. Rows marked `INVITE BY WHATSAPP` get no email. The greeting always includes both names when there are two ("Dear Sam Lee & Alex Kim,"), and one email goes to both addresses when there are two. Names appear exactly as typed.

## Send

Run these from Terminal, replacing `you@gmail.com` with your Gmail address:

```bash
cd ~/Desktop/wedding/site/emails
```

See who gets what (sends nothing):

```bash
python3 send_save_the_date.py
```

Send yourself one email in each language to check them:

```bash
python3 send_save_the_date.py --from you@gmail.com --test you@gmail.com
```

Send to everyone (it asks you to type `send` to confirm):

```bash
python3 send_save_the_date.py --from you@gmail.com --send
```

When asked, paste the app password and press Return. Nothing shows as you paste; that's normal.

## If sign-in fails

The script says "Gmail didn't accept the sign-in" and sends nothing. Check that you used the **app password** (not your Google password), that **2-Step Verification is on**, and that `--from` is the Gmail address the app password belongs to. If it still fails, delete the app password and make a new one.

## Good to know

- When sending from iCloud, the script saves a copy of each email in the iCloud Sent folder (Gmail does this itself). To add copies of emails sent before this existed: `--provider icloud --from you@icloud.com --copy-to-sent`, with `--since "2026-12-23 21:38"` and `--until "2026-12-23 22:00"` to limit it to a period. It emails nobody.
- To have replies go to a different address, add `--reply-to other@example.com`. The script shows the From and reply addresses before it sends.
- If an address would get more than one email (listed twice, in two languages, or already sent under other names), the script shows it and asks before sending: type `all`, `none`, or numbers such as `1,3`.
- A live report shows each email as it goes out, with progress and time left, then a summary with any refused addresses. Press Control-C to stop safely.
- It waits 5 seconds between emails. Gmail allows about 500 emails a day from a personal account, far more than a guest list needs. 150 guests takes about 13 minutes.
- If it stops partway (Wi-Fi drops, for example), run the same `--send` command again; it skips everyone in `sent-log.csv`.
- Sent emails appear in your Gmail **Sent** folder, and replies come to your Gmail inbox.
- To send from iCloud instead, add `--provider icloud` and use an Apple app-specific password.
