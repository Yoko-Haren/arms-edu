"""The ARMS email design, shared by every email the system sends: the logo and name on the brand gradient, one white
card, the body, and a footer. Built from tables and inline styles so it holds in Gmail, Outlook and phone mail apps,
and it fits a phone screen (the card is fluid up to 600px).

The logo is an image on the public site (settings.SITE_URL), because an email has no page of its own to load it from.
"""
from django.conf import settings
from django.utils.html import escape

BRAND = '#123499'
GRADIENT = 'linear-gradient(120deg,#123499,#5a67d8 55%,#764ba2)'
INK, MUTED, LINE, SOFT = '#2d3748', '#4a5568', '#e8ecf1', '#f5f7fb'


def site_url(path=''):
    """An absolute address on the public site, for links in emails."""
    return settings.SITE_URL + path


def logo_url():
    return site_url('/static/shared/logo/arms-logo-white.png')


def page(title, body, *, preheader=''):
    """A whole email: header with the logo and title, the body (HTML), and the footer."""
    hidden = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{escape(preheader)}</div>' if preheader else '')
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title></head>
<body style="margin:0;padding:0;background:{SOFT};font-family:'Segoe UI',Arial,sans-serif;color:{INK};">{hidden}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{SOFT};padding:28px 12px;"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {LINE};">
  <tr><td style="background:{BRAND};background-image:{GRADIENT};padding:22px 28px 24px;color:#ffffff;">
    <img src="{logo_url()}" alt="ARMS" width="150" style="display:block;width:150px;max-width:60%;height:auto;border:0;">
    <div style="font-size:22px;font-weight:800;margin-top:14px;line-height:1.3;">{escape(title)}</div>
  </td></tr>
  <tr><td style="padding:26px 28px 8px;font-size:15px;line-height:1.6;">{body}</td></tr>
  <tr><td style="padding:16px 28px 24px;border-top:1px solid {LINE};font-size:12px;color:#718096;line-height:1.6;">
    ARMS, Academic Records Management System<br>
    <a href="{site_url('/')}" style="color:{BRAND};text-decoration:none;">{escape(settings.SITE_URL.split('//')[-1])}</a>
    &middot; Questions? Reply to this email.
  </td></tr>
</table></td></tr></table></body></html>"""


def para(html, *, small=False):
    size, color = ('13px', MUTED) if small else ('15px', INK)
    return f'<p style="font-size:{size};line-height:1.6;color:{color};margin:0 0 14px;">{html}</p>'


def button(label, url):
    return (f'<p style="margin:22px 0;text-align:center;"><a href="{escape(url)}" style="display:inline-block;background:{BRAND};'
            f'color:#ffffff;text-decoration:none;font-weight:700;padding:12px 26px;border-radius:10px;font-size:15px;">{escape(label)}</a></p>')


def code_box(code):
    return (f'<div style="font-size:30px;font-weight:800;letter-spacing:8px;text-align:center;color:{BRAND};background:{SOFT};'
            f'border-radius:12px;padding:16px;margin:6px 0 18px;">{escape(code)}</div>')


def facts(rows):
    """A small two-column table of label and value (values may carry HTML the caller escaped)."""
    cells = ''.join(f'<tr><td style="padding:8px 12px;color:{MUTED};font-size:13px;white-space:nowrap;border-bottom:1px solid {LINE};">'
                    f'{escape(label)}</td><td style="padding:8px 12px;font-size:15px;border-bottom:1px solid {LINE};">{value}</td></tr>'
                    for label, value in rows)
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{SOFT};border-radius:12px;'
            f'margin:4px 0 18px;">{cells}</table>')


def steps(items):
    lis = ''.join(f'<li style="margin:0 0 6px;">{item}</li>' for item in items)
    return f'<ol style="margin:0 0 16px;padding-left:20px;font-size:15px;line-height:1.6;color:{INK};">{lis}</ol>'
