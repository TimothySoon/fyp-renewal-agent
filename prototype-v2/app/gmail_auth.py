"""Connect the prototype to a TEST Gmail account. Run from the prototype-v2 folder:

    .venv\\Scripts\\python -m app.gmail_auth        sign in once in the browser, save the token
    .venv\\Scripts\\python -m app.gmail_auth test   send one test email to the sandbox address
                                                   and list the 3 newest inbox subjects

Prints only the account address and the next step, never the token or the client secret.
See GMAIL_SETUP.md.
"""
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from . import mailer  # noqa: E402


def sign_in():
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds_file, token_file = mailer.credentials_file(), mailer.token_file()
    if not creds_file.exists():
        print(f"No OAuth client file at {creds_file}.")
        print("Download the Desktop app OAuth client JSON from Google Cloud and save it there.")
        print("See GMAIL_SETUP.md, step 2.")
        return 1
    flow = InstalledAppFlow.from_client_secrets_file(str(creds_file), mailer.SCOPES)
    print("A browser window opens. Sign in with the TEST Gmail account and allow access.")
    creds = flow.run_local_server(port=0, open_browser=True)
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    if not mailer.connect_for_cli():
        print(f"Saved the token, but Gmail does not work yet: {mailer.status_error()}")
        return 1
    print(f"Connected as {mailer.account()}")
    print(f"Token saved to {token_file}")
    print("Next step: .venv\\Scripts\\python -m app.gmail_auth test")
    return 0


def test():
    if not mailer.connect_for_cli():
        print(f"Gmail does not work: {mailer.status_error()}")
        return 1
    to = mailer.send_test_email()
    print(f"Connected as {mailer.account()}")
    print(f"Sent one test email to {to}")
    print("Newest inbox subjects:")
    for subject in mailer.newest_subjects(3):
        print(f"  - {subject}")
    print("Next step: set EMAIL_MODE=gmail in .env and restart the server.")
    return 0


if __name__ == "__main__":
    sys.exit(test() if sys.argv[1:] == ["test"] else sign_in())
