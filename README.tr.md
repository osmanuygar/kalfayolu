# Kalfa Yolu

[English](README.md) · **Türkçe**

**AI'ın senin için yazdığı koddan üretilen, AI'sız, kısa alıştırmalar. Her LLM ile çalışır; git ya da test
paketi gerekmez.**

> **İsim nereden geliyor?** Zanaatta *kalfa*, çıraklığı geride bırakmış ama henüz usta olmamış kişidir;
> işi izleyerek değil, kendi eliyle yaparak öğrenir. *Kalfa Yolu*, çıraklıktan ustalığa giden bu yolun adı.
> Buradaki kalfa yazılım değil, sensin: agent işi yapar, sen de elini sıcak tutarsın.

AI asistanları işi bitiriyor, ama izleyen kişinin pratiği azalıyor. Kalfa Yolu, AI'ın senin için yaptıklarını
arka planda sessizce toplar ve kısa alıştırmalara çevirir:

- **Yazdığı kod:** Fonksiyonlar sonradan küçük hatalarla bozulur, sen de elle düzeltirsin.
- **Yaptığı kurulumlar** (sunucu kurmak, yapılandırma dosyası yazmak, Docker'ı ayağa kaldırmak): Önce her
  adımı öğrenirsin, sonra boşluk doldurma, sıralama ve "neden" sorularıyla tekrar edersin.

```
AI kod yazar → arka planda yakalanır (MCP / hook / yapıştırma)
             → bir hata eklenir ya da gövde silinir → sen çözersin
             → senin sürümün aynı girdilerle orijinalle karşılaştırılır → tekrar takvimi
```

- **Her LLM.** Claude Code, Claude Desktop, Cursor, Windsurf ve diğer MCP istemcileri kodu kendiliğinden
  yakalar. Tarayıcıdaki bir sohbet için cevabı `kalfayolu add` komutuna yapıştırman yeterli.
- **Git yok, test paketi yok.** Doğru cevap orijinal fonksiyondur: senin sürümün ve orijinal aynı girdilerle
  çalıştırılır, sonuçlar karşılaştırılır.
- **Alıştırma için LLM gerekmez.** Alıştırmalar sözdizimi ağacından üretilir.
- **Yerel.** Ağ bağlantısı kurmaz. Her şey `~/.kalfayolu` içinde saklanır.
- **Çalışma zamanı bağımlılığı yok.** Python 3.10+ yeterli.

Çıktılar varsayılan olarak İngilizcedir. Türkçe çıktı ve lab'lar için: `export KALFAYOLU_LANG=tr`

## Kurulum

```bash
pipx install git+https://github.com/osmanuygar/kalfayolu
kalfayolu install     # Claude Code: hook'u ekler ve MCP sunucusunu kaydeder
```

`kalfayolu install` diğer ayarlarına dokunmaz, `settings.json` dosyasını ilk değiştirdiğinde yedeğini alır ve
tekrar çalıştırmak güvenlidir. `--dry-run` neyi değiştireceğini gösterir; `--no-hook` / `--no-mcp` bir kısmı
atlar. `claude` komutu yoksa diğer istemcilere yapıştırman için MCP ayarını yazdırır. `kalfayolu uninstall`
ikisini de kaldırır (`--purge` verilerini de siler).

## Kod toplama

Birini ya da birkaçını seç; hepsi aynı havuzu besler.

**MCP (her MCP istemcisi, arka planda).** Sunucu, agent'a yazdığı her Python fonksiyonunu `kalfayolu_capture`
aracına göndermesini söyler. `kalfayolu install` bunu Claude Code'a kaydeder; elle:

```bash
claude mcp add kalfayolu -s user -- kalfayolu mcp
```

Diğer istemciler için `kalfayolu mcp` komutuyla bir stdio sunucusu ekle.

**Claude Code hook'u (agent'ın iş birliği gerekmez).** `kalfayolu install` bunu ekler; elle,
`~/.claude/settings.json` dosyasına:

```json
{"hooks": {"PostToolUse": [{"matcher": "Write|Edit|MultiEdit|Bash",
                            "hooks": [{"type": "command", "command": "kalfayolu hook"}]}]}}
```

Yalnızca agent'ın gerçekten düzenlediği Python fonksiyonları kaydedilir. Aynı oturumda çalışan kabuk
komutları ve yazılan yapılandırma dosyaları bir kurulum olarak kaydedilir; ama bir oturum ancak gerçekten bir
şey kurduysa ya da yapılandırdıysa (paket yöneticileri, Docker, systemctl, yapılandırma dosyaları...) kurulum
olarak görünür. `ls`, `git status` ya da `pytest` gibi rutin komutlar dışarıda kalır. Hook hiçbir şey yazdırmaz
ve hiçbir zaman hata vermez.

**Yapıştırma (ChatGPT, Gemini ya da herhangi bir sohbet).** Cevabın tamamını yapıştır. ```` ```python ````
blokları kod alıştırmasına, ```` ```bash ```` ve yapılandırma blokları (YAML, TOML, nginx, Dockerfile...) bir
kuruluma dönüşür; her bloktan önceki cümle o adımın nedeni olarak saklanır:

```bash
pbpaste | kalfayolu add -            # ya da: kalfayolu add, sonra yapıştır ve Ctrl-D'ye bas
kalfayolu add utils.py --name utils  # bir dosya; aynı --name ile sonradan güncellenir
```

## Kullanım

| Komut | Ne yapar |
|---|---|
| `kalfayolu next` | Sıradaki alıştırmayı hazırlar |
| `kalfayolu next --kind fix` | Eklenmiş bir hatayı bul ve düzelt |
| `kalfayolu next --kind write` | Bir fonksiyon gövdesini sıfırdan yaz |
| `kalfayolu next --hard` | Hatanın yerini gösterme |
| `kalfayolu check` | Çözümünü orijinalle karşılaştırır |
| `kalfayolu hint` | Kademeli ipucu verir (sonuç "yardımlı" sayılır) |
| `kalfayolu giveup` | Çözümü gösterir, yarın yeniden sorar |
| `kalfayolu setup [id]` | Kaydedilmiş bir kurulumu öğren, sonra tekrar et |
| `kalfayolu setup <id> --steps` | Kaydedilen adımları yalnızca listeler |
| `kalfayolu lab [id]` | Olay analizi pratiği |
| `kalfayolu report` | Beceri haritası, güven farkı ve puanlanamayan fonksiyonlar |
| `kalfayolu status --quiet` | Bekleyen bir şey varsa tek satır yazar (kabuk istemine koyabilirsin) |
| `kalfayolu install` / `uninstall` | Claude Code'a bağlar (hook + MCP sunucusu) ya da bağlantıyı kaldırır |
| `kalfayolu clean` | Kapanmış alıştırmaların klasörlerini ve eski yedekleri siler |

Fonksiyonlar 1, 3, 7, 16, 35 ve 90 gün sonra, mümkünse farklı türde bir hatayla geri gelir.

## Puanlama nasıl çalışır

Her fonksiyon için girdiler tip ipuçlarından, varsayılan değerlerden ve gövdesindeki sabitlerden üretilir;
agent'ın `kalfayolu_capture` ile gönderdiği örnekler önce kullanılır. Orijinalin `TypeError` ile reddettiği
girdiler ve tekrarlanamayan sonuçlar atılır. Bir hata ancak bu girdiler onu ortaya çıkarıyorsa alıştırma olur.
Çözümün her girdide aynı sonucu verirse (ya da aynı türde hata fırlatırsa) geçer; yani farklı yazılmış ama
eşdeğer bir çözüm de geçer.

Yalnızca tanımlar çalıştırılır: en üst seviyedeki çağrılar ve `if __name__ == "__main__":` blokları atlanır.

## Güvenlik

AI'ın yazdığı kod güvenilmez kabul edilir: bir agent, prompt injection ile zararlı bir şeyi kaydetmeye
yönlendirilebilir, ve o kod daha sonra agent'ın kendi izin sisteminin dışında çalışır. Bu yüzden dört katmanla
kilitlenir:

1. **Çalıştırmadan önce statik kontrol.** Yalnızca saf standart kütüphane modülleri import edilebilir (`math`,
   `re`, `json`, `datetime`, `decimal`, `dataclasses`, `collections`, `os.path`...). Yansıma (reflection)
   reddedilir: `getattr`, `eval`, `exec`, `open`, `__class__`, `__subclasses__`, `__globals__` ve benzerleri;
   `operator.attrgetter` ve `typing.get_type_hints` (metni çalıştırır) gibi dolaylı yollar; izinli bir modülün
   üzerinden başka modüllere uzanmak (`shlex.sys`, `random._os`); ve Python'un iç yapılarının adını geçiren
   metinler. Kontrolden geçemeyen fonksiyonlar `kalfayolu report` içinde listelenir ve hiç çalıştırılmaz.
2. **Kilitli süreç.** Her çalıştırma, [çalışma anı audit hook'u](https://peps.python.org/pep-0578/) olan yeni
   bir Python sürecidir. Statik kontrolden bir şey kaçsa bile dosyaya yazmayı, Python'un kendi kütüphanesi
   dışında dosya okumayı, ağı, alt süreçleri ve diğer yan etkileri reddeder. Kod çalışırken yalnızca izinli
   modüller ve onların saf C yardımcılarından oluşan kısa bir liste yüklenebilir; böylece `_ctypes`,
   `_posixsubprocess` ya da `_winapi` gibi alt düzey modüllere ulaşılamaz.
3. **İşletim sistemi sandbox'ı.** Bu katmanı çekirdek uygular; Python düzeyindeki iki kontrol de atlatılsa
   bile ayakta kalır. macOS'ta `sandbox-exec` ağı, başka program çalıştırmayı, dosyaya yazmayı ve ev dizinini,
   `/private/var`, `/private/etc`, Homebrew'un verilerini (`/opt/homebrew/var`) ve diğer özel yerleri okumayı
   engeller; yalnızca Python ve geçici çalışma
   klasörü okunabilir. Linux'ta [bubblewrap](https://github.com/containers/bubblewrap)
   (`apt install bubblewrap`) kodu ağ olmadan ve neredeyse boş bir dosya sisteminde çalıştırır: yalnızca
   Python, sistem kütüphaneleri ve çalışma klasörü, salt okunur. Ev dizinin, `/root` ve `/etc` içeride hiç
   yoktur. Bubblewrap başka bir programın başlatılmasını yasaklayamaz, ama böyle bir program da aynı boş
   kutunun içinde kalır; audit hook ve süreç limitleri de bunu zaten reddeder.

   Sandbox ilk kullanımdan önce kendini sınar (Python açılmalı ve çalışma klasörü dışındaki bir dosya
   okunamamalı). Hangisinin etkin olduğunu `kalfayolu report` gösterir. `KALFAYOLU_SANDBOX=auto` (varsayılan)
   çalışıyorsa sandbox'ı kullanır, çalışmıyorsa diğer katmanlarla devam eder; `required` sandbox olmadan AI
   kodunu çalıştırmayı reddeder; `off` sandbox'ı kapatır. Sandbox çalışmaz hale gelirse `kalfayolu next` seni
   uyarır. Windows'ta henüz işletim sistemi sandbox'ı (ve kaynak limitleri) yok; bu yüzden orada
   `KALFAYOLU_SANDBOX=off` ayarlamadıkça AI kodu çalıştırılmaz.
4. **Okunacak sır yok.** Süreç boş bir ortamla başlar (token, anahtar ya da `HOME` yok). Geçici bir çalışma
   klasörü, çağrı ve çalıştırma başına zaman sınırı, Unix'te de kaynak limitleri (CPU, dosya yazma yok, yeni
   süreç yok, işletim sistemi destekliyorsa bellek) uygulanır. Kodun kendi çıktısı atılır, böylece sahte sonuç
   üretemez.

Kaydedilen metinler de dikkatle işlenir:

- Kurulumlarda ve lab'larda şifreler, token'lar ve anahtarlar maskelenir (`--password x`, `-u user:pass`,
  `mysql -p...`, `Bearer ...`, kimlik bilgisi içeren URL'ler, private key blokları, GitHub/Anthropic/OpenAI/
  Slack/Google/AWS anahtar biçimleri). `.env` dosyalarındaki bütün değerler gizlenir; `credentials.json`,
  `id_rsa`, `*.pem`, `*.key`, `.npmrc` ya da `~/.kube/config` gibi dosyalar hiç kaydedilmez. Sır yazdıran
  komutlar (`env`, `printenv`) atlanır ve bir komutun çıktısından yalnızca son satır saklanır.
- Kalfa Yolu'nun yazdırdığı her şeyden terminal kontrol dizileri temizlenir; böylece kayıtlı bir metin
  ekranını değiştiremez ya da panona yazamaz.
- Girdi boyutları sınırlıdır (kod 200 KB, yapıştırılan metin 1 MB, lab'lar 100 KB, MCP mesajları 2 MB) ve
  güvenilmez metni tarayan her desen doğrusal sürede çalışır.
- `~/.kalfayolu` yalnızca senin kullanıcına açıktır (`0700`).

Hiçbir filtre kusursuz değildir. Bir şey paylaşmadan önce neyin kaydedildiğine bak
(`kalfayolu setup <id> --steps`) ve kendin çalıştırmayacağın kodu kaydetme. Kalfa Yolu'nun üçüncü parti
çalışma zamanı bağımlılığı yoktur.

Bunların herhangi birini atlatmanın bir yolunu bulduysan lütfen gizli olarak bildir: bkz. [SECURITY.md](SECURITY.md).

## Kurulumlar: AI'ın senin için kurduklarını öğrenmek

Bir agent bilmediğin bir şeyi kurduğunda ya da yapılandırdığında, Kalfa Yolu bunu kaydeder ve öğrenmene
yardım eder.

1. **Öğren.** `kalfayolu setup <id>` adımların üzerinden geçer. Her adımda önce sence ne yaptığını yazarsın,
   sonra nedenini ve sık yapılan bir hatayı görürsün. Önce tahmin etmek, cevabı yalnızca okumaktan daha
   kalıcı kılar.
2. **Tekrar et.** Ertesi günden itibaren aynı kurulum birkaç soruyla geri gelir: bir komutun ya da
   yapılandırma satırının boşluk bırakılmış kısmını doldurmak, adımları sıraya koymak, bir adımın neden
   gerekli olduğunu seçmek. Cevaplar kaydedilenle karşılaştırılır; alıştırma sırasında hiçbir şey üretilmez.
   Tekrarlar aynı 1, 3, 7, 16, 35, 90 günlük takvimi izler.

Nedenler agent'tan gelir: sen onay verdikten sonra MCP üzerinden adımları `kalfayolu_capture_setup` ile, her
birinin kısa bir nedeniyle kaydeder. Yalnızca hook'un kaydettiği bir kurulumda neden bulunmaz; yine de adım
adım öğrenme, boşluk doldurma ve sıralama soruları gelir, açıklayamadığın adımları araştırman önerilir.

Şifreler, token'lar ve anahtarlar maskelenir; kimlik bilgisi dosyaları hiç kaydedilmez
(bkz. [Güvenlik](#güvenlik)).

## Olay analizi lab'ları

Kanıt topla, kendi teorini yaz, sonra kök nedeni ve ilk müdahaleyi seç. Üç kurgusal senaryo var:

- `clickhouse-stuck-mutation`: güncellemeler uygulanmıyor
- `kafka-rebalance-loop`: tüketiciler sağlıklı görünürken gecikme büyüyor
- `trino-small-files`: aynı sorgu her hafta yavaşlıyor

Kendi lab'ını yazmak için `kalfayolu/labs/tr/` içinden bir dosyayı `~/.kalfayolu/labs/` klasörüne kopyala ve
`id` değerini değiştir.

## Agent neler yapabilir

Agent MCP üzerinden kod kaydedebilir, onayınla bir kurulumu kaydedebilir, alıştırma başlatabilir, özetini
okuyabilir ve yine onayınla gerçek bir olayı lab'a çevirebilir. MCP araçları hiçbir zaman çözüm döndürmez.
Alıştırma dosyalarını okumaması yalnızca agent'a verilmiş bir talimattır, teknik bir engel değildir; bu yüzden
alıştırma klasöründe agent açma.

Bu yolla eklenen lab'larda şifreler, token'lar, e-postalar ve IP adresleri maskelenir. Filtre basittir:
paylaşmadan önce dosyayı oku.

## İşe yarıyor mu?

Bu henüz kanıtlanmadı, bu yüzden araç kontrol etmene izin veriyor. Fonksiyonların yaklaşık %20'si hiç pratik
yapmayacağın bir kontrol grubuna ayrılır. 21 gün sonra `kalfayolu next --probe` iki gruptan da soru çeker,
`kalfayolu report` da sonuçları karşılaştırır. Pratik yaptığın fonksiyonlarda daha başarılı değilsen, araç
sana yardım etmiyor demektir. Küçük sayılardan sonuç çıkarma.

## Sınırlar

- Kurulum soruları ancak kaydedilenler kadar iyidir: agent'ın nedenleri olmadan "neden" soruları çıkmaz, ve
  bir boşluğun kabul edilmeyen başka bir doğru cevabı olabilir.
- Kod alıştırmaları yalnızca Python'u ve yalnızca en üst seviyedeki fonksiyonları destekler (metotlar ya da
  async fonksiyonlar değil).
- Bir fonksiyonun girdileri sabit değerlerden kurulabilmelidir: sayılar, metinler, listeler, sözlükler,
  kümeler, demetler ve `None`. Kendi sınıflarını alan fonksiyonlar örnek gerektirir, yoksa puanlanamaz.
- Kod alıştırmaları yalnızca standart kütüphanenin saf modülleriyle yazılmış fonksiyonları kullanır; üçüncü
  parti paket gerektiren (`numpy`, `requests`...) ya da dosyaya veya ağa dokunan kod çalıştırılmaz.
- Eklenen hatalar küçüktür: sınırlar, boolean mantığı, aritmetik, koruma koşulları ve döngüler. Tasarım
  hatalarını kapsamaz.
- Üretilen girdiler tam bir test paketi değildir: yalnızca kimsenin denemediği girdilerde farklı davranan bir
  çözüm geçebilir.

## İlgili çalışmalar

- [How AI Impacts Skill Formation](https://arxiv.org/abs/2601.20245) (Shen & Tamkin, 2026)
- [learning-opportunities](https://github.com/DrCatHicks/learning-opportunities)
- [teachback](https://github.com/pedroven/teachback)

## Geliştirme

```bash
pip install -e . pytest mcp
python -m pytest
```

CI ayrıca lint ve tip denetimi yapar; push etmeden önce bunları da çalıştır:

```bash
pip install ruff==0.17.8 mypy==2.5.0
ruff check .
mypy
```

## Lisans

[MIT](LICENSE)
