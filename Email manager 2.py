import os
import csv
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from pathlib import Path
 
 # Optional dependencies — install as needed:
# pip install jinja2 anthropic
try:
    from jinja2 import Template
    JINJA2_AVAILABLE = True
except ImportError:
    JINJA2_AVAILABLE = False

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False


# ─────────────────────────────────────────
#  SMTP PROVIDER PRESETS
# ─────────────────────────────────────────
SMTP_PROVIDERS = {
    "gmail":    {"host": "smtp.gmail.com",    "port": 465, "ssl": True},
    "outlook":  {"host": "smtp.office365.com","port": 587, "ssl": False},
    "yahoo":    {"host": "smtp.mail.yahoo.com","port": 465, "ssl": True},
    "sendgrid": {"host": "smtp.sendgrid.net", "port": 587, "ssl": False},
    "custom":   {"host": "",                  "port": 587, "ssl": False},
}


# ─────────────────────────────────────────
#  CORE EMAIL MANAGER CLASS
# ─────────────────────────────────────────
class EmailManager:
    """
    All-in-one email manager supporting:
    - Plain text & HTML emails
    - Jinja2 templates
    - Bulk sending from CSV
    - AI-generated content (Claude)
    - File attachments
    - Multiple SMTP providers
    """

    def __init__(self, sender_email: str, password: str, provider: str = "gmail", **custom_smtp):
        """
        Args:
            sender_email : Your email address.
            password     : App password (NOT your login password).
            provider     : One of 'gmail', 'outlook', 'yahoo', 'sendgrid', 'custom'.
            custom_smtp  : host=, port=, ssl= when provider='custom'.
        """
        self.sender = sender_email
        self.password = password

        cfg = SMTP_PROVIDERS.get(provider, SMTP_PROVIDERS["custom"])
        self.host = custom_smtp.get("host", cfg["host"])
        self.port = custom_smtp.get("port", cfg["port"])
        self.use_ssl = custom_smtp.get("ssl",  cfg["ssl"])

        # Claude client (lazy-loaded)
        self._ai_client = None

    # ── internal ──────────────────────────
    def _connect(self):
        """Return an authenticated SMTP connection."""
        if self.use_ssl:
            server = smtplib.SMTP_SSL(self.host, self.port)
        else:
            server = smtplib.SMTP(self.host, self.port)
            server.starttls()
        server.login(self.sender, self.password)
        return server

    def _build_message(
        self,
        to: str,
        subject: str,
        body: str,
        html: bool = False,
        attachments: list[str] | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
    ) -> MIMEMultipart:
        """Assemble a MIMEMultipart email message."""
        msg = MIMEMultipart("mixed")
        msg["Subject"] = subject
        msg["From"]    = self.sender
        msg["To"]      = to
        if cc:
            msg["Cc"]  = ", ".join(cc)

        # Body
        mime_type = "html" if html else "plain"
        msg.attach(MIMEText(body, mime_type))

        # Attachments
        for filepath in (attachments or []):
            path = Path(filepath)
            if not path.exists():
                print(f"  [!] Attachment not found: {filepath}")
                continue
            with open(path, "rb") as f:
                part = MIMEBase("application", "octet-stream")
                part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", f'attachment; filename="{path.name}"')
            msg.attach(part)

        return msg

    # ── 1. Send a single email ─────────────
    def send(
        self,
        to: str | list[str],
        subject: str,
        body: str,
        html: bool = False,
        attachments: list[str] | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
    ):
        """
        Send a single email.

        Args:
            to          : Recipient email or list of emails.
            subject     : Email subject line.
            body        : Email body (plain text or HTML).
            html        : Set True when body contains HTML.
            attachments : List of file paths to attach.
            cc / bcc    : Lists of CC / BCC addresses.
        """
        recipients = [to] if isinstance(to, str) else to
        all_recipients = recipients + (cc or []) + (bcc or [])

        msg = self._build_message(
            to=", ".join(recipients),
            subject=subject,
            body=body,
            html=html,
            attachments=attachments,
            cc=cc,
            bcc=bcc,
        )

        with self._connect() as server:
            server.sendmail(self.sender, all_recipients, msg.as_string())
        print(f"✓ Email sent → {', '.join(recipients)}")

    # ── 2. Send from a Jinja2 template ────
    def send_from_template(
        self,
        to: str,
        subject: str,
        template_str: str,
        context: dict,
        html: bool = True,
        attachments: list[str] | None = None,
    ):
        """
        Render a Jinja2 template and send.

        Args:
            template_str : Jinja2 template string (use {{ variable }} placeholders).
            context      : Dict of variables to inject into the template.

        Example:
            template_str = "<p>Hi {{ name }}, your order {{ order_id }} shipped!</p>"
            context      = {"name": "Alice", "order_id": "1234"}
        """
        if not JINJA2_AVAILABLE:
            raise ImportError("Run: pip install jinja2")

        body = Template(template_str).render(**context)
        self.send(to, subject, body, html=html, attachments=attachments)

    # ── 3. Bulk email from CSV ─────────────
    def send_bulk(
        self,
        csv_path: str,
        subject: str,
        template_str: str,
        html: bool = True,
        attachments: list[str] | None = None,
        email_column: str = "email",
    ):
        """
        Send personalised emails to every row in a CSV file.

        CSV columns are available as template variables.
        One column must hold the recipient address (default: 'email').

        Example CSV:
            email,name,order_id,delivery_date
            alice@example.com,Alice,1001,May 5th
            bob@example.com,Bob,1002,May 6th
        """
        if not JINJA2_AVAILABLE:
            raise ImportError("Run: pip install jinja2")

        with open(csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        print(f"Sending bulk emails to {len(rows)} recipients…")
        success, failed = 0, 0

        for i, row in enumerate(rows, 1):
            recipient = row.get(email_column, "").strip()
            if not recipient:
                print(f"  [!] Row {i}: missing email, skipping.")
                failed += 1
                continue
            try:
                body = Template(template_str).render(**row)
                self.send(recipient, subject, body, html=html, attachments=attachments)
                success += 1
            except Exception as e:
                print(f"  [!] Failed for {recipient}: {e}")
                failed += 1

        print(f"\nBulk send complete — ✓ {success} sent, ✗ {failed} failed.")

    # ── 4. AI-generated email (Claude) ─────
    def send_ai_generated(
        self,
        to: str,
        subject: str,
        prompt: str,
        api_key: str | None = None,
        html: bool = False,
        attachments: list[str] | None = None,
    ):
        """
        Use Claude to draft the email body, then send it.

        Args:
            prompt  : Describe the email situation or goal.
            api_key : Anthropic API key (or set ANTHROPIC_API_KEY env var).

        Example:
            prompt = "Follow up on a job application sent 2 weeks ago to Acme Corp for a Python role"
        """
        if not ANTHROPIC_AVAILABLE:
            raise ImportError("Run: pip install anthropic")

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise ValueError("Provide api_key or set ANTHROPIC_API_KEY environment variable.")

        if self._ai_client is None:
            self._ai_client = anthropic.Anthropic(api_key=key)

        print("Generating email with Claude…")
        response = self._ai_client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=1000,
            messages=[{
                "role": "user",
                "content": (
                    f"Write a professional email for this situation:\n{prompt}\n\n"
                    "Return ONLY the email body — no subject line, no explanation."
                    + (" Format it in clean HTML." if html else "")
                ),
            }],
        )
        body = response.content[0].text.strip()
        print("✓ Email content generated.")
        self.send(to, subject, body, html=html, attachments=attachments)

    # ── 5. Generate content only (no send) ─
    def generate_content(self, prompt: str, api_key: str | None = None, html: bool = False) -> str:
        """
        Return AI-generated email body without sending.
        Useful for previewing before committing to send.
        """
        if not ANTHROPIC_AVAILABLE:
            raise ImportError("Run: pip install anthropic")

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise ValueError("Provide api_key or set ANTHROPIC_API_KEY environment variable.")

        if self._ai_client is None:
            self._ai_client = anthropic.Anthropic(api_key=key)

        response = self._ai_client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=1000,
            messages=[{
                "role": "user",
                "content": (
                    f"Write a professional email for this situation:\n{prompt}\n\n"
                    "Return ONLY the email body — no subject line, no explanation."
                    + (" Format it in clean HTML." if html else "")
                ),
            }],
        )
        return response.content[0].text.strip()


# ─────────────────────────────────────────
#  USAGE EXAMPLES
# ─────────────────────────────────────────
if __name__ == "__main__":

    # ── Setup ──────────────────────────────
   email_address = os.environ.get("EMAIL_ADDRESS")
   email_password = os.environ.get("EMAIL_PASSWORD")
   if not email_address or not email_password:
        raise SystemExit(
            "Set EMAIL_ADDRESS and EMAIL_PASSWORD environment variables with your real SMTP credentials before running this script."
        )
   em = EmailManager(
        sender_email=email_address,
        password=email_password, # Use an app password, NOT your login password
        provider="gmail",   # or 'outlook', 'yahoo', 'sendgrid', 'custom'
    )

    # ── 1. Plain text email ────────────────
   em.send(
        to="friend@example.com",
        subject="Hello from Python!",
        body="Hi there,\n\nThis is a plain text email sent from Python.\n\nCheers!",
    )

    # ── 2. HTML email ──────────────────────
   em.send(
        to="friend@example.com",
        subject="HTML Email Test",
        body="<h2>Hello!</h2><p>This email uses <strong>HTML formatting</strong>.</p>",
        html=True,
    )

    # ── 3. Templated email ─────────────────
   TEMPLATE = """
    <h2>Hi {{ name }},</h2>
    <p>Your order <strong>#{{ order_id }}</strong> has shipped!</p>
    <p>Expected delivery: <strong>{{ delivery_date }}</strong></p>
    <p>Thanks for shopping with us.</p>
    """
   em.send_from_template(
        to="customer@example.com",
        subject="Your Order Has Shipped!",
        template_str=TEMPLATE,
        context={"name": "Alice", "order_id": "9821", "delivery_date": "May 5th"},
    )

    # ── 4. Bulk email from CSV ─────────────
    # CSV format: email,name,order_id,delivery_date
    # em.send_bulk(
    #     csv_path="customers.csv",
    #     subject="Your Order Has Shipped!",
    #     template_str=TEMPLATE,
    # )

    # ── 5. Email with attachment ───────────
   em.send(
        to="boss@example.com",
        subject="Monthly Report",
        body="Hi,\n\nPlease find the monthly report attached.\n\nBest regards.",
        attachments=["report.pdf", "data.xlsx"],   # file paths
    )

    # ── 6. AI-generated email ──────────────
    # em.send_ai_generated(
    #     to="hr@acme.com",
    #     subject="Follow-up: Python Developer Application",
    #     prompt="Following up on a Python developer job application sent 2 weeks ago to Acme Corp",
    #     api_key=os.environ.get("ANTHROPIC_API_KEY"),
    # )

    # ── 7. Preview AI content before sending ──
    # content = em.generate_content(
    #     prompt="Apologise for missing a team meeting and reschedule for next week"
    # )
    # print(content)
    # Confirm, then send manually
# pyright: ignore[reportMissingImports]
