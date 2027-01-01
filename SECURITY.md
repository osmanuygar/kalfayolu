# Security policy

*Türkçe özet en altta.*

## Reporting a vulnerability

Please **don't open a public issue** for a security problem. Report it privately through GitHub:
**Security** tab → **Report a vulnerability** (private vulnerability reporting). Include what you did, what
happened, and the Kalfa Yolu version (`python -c "import kalfayolu; print(kalfayolu.__version__)"`), Python
version and operating system.

You can expect a first answer within a week. Once a fix is released, the report is credited in the
[changelog](CHANGELOG.md) unless you prefer otherwise.

## Supported versions

Only the latest release gets security fixes.

| Version | Supported |
|---|---|
| 0.3.x | Yes |
| < 0.3 | No |

## What counts as a vulnerability

Kalfa Yolu runs code that an AI wrote, and an agent can be steered by a prompt injection into capturing
something harmful. The [Security](README.md#security) section of the README describes the four layers that
contain that code. In scope:

- **Escaping the containment:** captured code that writes files, reads files outside Python's library and the
  work folder, opens network connections, starts processes, reads environment variables, or outlives its time
  limit. This is most serious when it works with the OS sandbox active (`kalfayolu report` shows it). Please
  say which layers you got past.
- **Leaking secrets:** a password, token or key that ends up unmasked in a recorded setup or lab, or a
  credential file that gets recorded.
- **Terminal injection:** stored text that can control your terminal when Kalfa Yolu prints it.
- **Denial of service** from a small input: a pattern or parser that takes far longer than its input size
  suggests.

Out of scope:

- Running with `KALFAYOLU_SANDBOX=off`, or on a system without an OS sandbox, and getting past the
  Python-level layers alone. Those layers are defence in depth; report it anyway if you find a way, but it is
  not treated as a critical issue.
- Attacks that need write access to `~/.kalfayolu` or to the Python installation Kalfa Yolu uses.
- The agent ignoring the instruction not to read exercise files: that is documented as an instruction, not a
  barrier.

## Türkçe özet

Bir güvenlik açığı bulduysan **herkese açık issue açma**. GitHub'da **Security** sekmesi → **Report a
vulnerability** yoluyla gizli olarak bildir. Ne yaptığını, ne olduğunu ve Kalfa Yolu, Python ve işletim sistemi
sürümlerini yaz. Bir hafta içinde ilk cevap verilir. Güvenlik düzeltmeleri yalnızca son sürüme yapılır.
Kapsamdaki en önemli konu, AI kodunun kapalı ortamdan kaçmasıdır (dosya, ağ, süreç, ortam değişkeni); özellikle
işletim sistemi sandbox'ı açıkken.
