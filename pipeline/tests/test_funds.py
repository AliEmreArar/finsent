"""Fund portfolio reports: the PDF layouts, how a reading is checked and dated, the fetch plan,
the look-through figures.

The report texts below are made up in the real layouts (what pdfplumber, or the OCR step, gives
for each of them); no real fund's figures are used.
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from finsent import fund_reports, funds
from finsent.config import get_settings

CUSTODIAN = """TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE SENEDİ YOĞUN FON)
Ekim-2026
I-FONU TANITICI BİLGİLER
A-)Fonun Adı : TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE
SENEDİ YOĞUN FON)
B-)Kurucunun Ünvanı :
ÖRNEK PORTFÖY YÖNETİMİ A.Ş.
C-)Yöneticinin Ünvanı : ÖRNEK PORTFÖY YÖNETİMİ A.Ş.
D-)Toplam Değer/Net Varlık Değeri : 10.000.000,00
E-) Katılma Payı Sayısı : 4.000.000,000
F-)Fonun Kuruluş Tarihi : 08 Nisan 2025
G-)Fonun Süresi : Süresizdir.
II-FONUN PERFORMANSINA İLİŞKİN BİLGİLER
A-)Ay Sonu Pay Fiyatı (TL) : 2,500000
B-)Önceki Ay Pay Fiyatı (TL) : 2,750000
C-)Aylık Pay Fiyatı Artış Oranı (TL) : -9,09
D-)Yılbaşına Göre Fiyat Artış Oranı : 12,50
E-)Yıllık Pay Fiyatı Artış Oranı : 20,00
F-)Aylık Ortalama Portföydeki Menkul Kıymetler Yüzdesi
a-)Hisse Senedi : 88,50
b-)Hazine Bonosu : 0,00
g-)TPP-TPP Borçlanma : 0,00
g2-)BPP-BPP Borçlanma : 0,00
o-)Yatırım Fonu : 6,25
r-)Repo-Trepo : 5,25
t-) Vaad Sözleşmesi İşlemleri : 0.00
G-)Aylık Ortalama Portföy Devir Hızı (TL)
a-)Hisse Senedi : 0,25
H-)Portföyün Ortalama Vadesi : 1,00
I-)Katılma Payı İhraçlarından Kaynaklanan Nakit Girişleri (TL) : 150.000,00
İ-)Katılma Payı İadelerinden Kaynaklanan Nakit Çıkışları (TL) : 420.500,50
III-FON PORTFÖY DEĞERİ TABLOSU
VADEYE NOMİNAL FAİZ SATIN İÇ BORSA TOPLAMTOPLAM
DÖVİZ İHRAÇCI VADE BİRİM ALIŞ REPO TEMİNAT NET DÖNÜŞ GÜNLÜK BR GRUP
HİSSE SENETLERİ
Hisse Türk
AAAAA TL BİRİNCİ 10.000,00 95,500000 05/10/26 80100517 100,000000 1.000.000,00 20,00 10,00 10,00
SANAYİ TREAAAAA0011
A.Ş.
AAAAA TL BİRİNCİ -1.000,00 95,500000 30/10/26 80100517 100,000000 -100.000,00 -2,00 -1,00 -1,00
SANAYİ TREAAAAA0011
A.Ş.
BBBBB TL İKİNCİ GYO TREBBBBB0027 400.000,00 5,250000 02/10/26 80100511 5,000000 2.000.000,00 40,00 20,00 20,00
TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE SENEDİ YOĞUN FON)
Ekim-2026
VADEYE NOMİNAL FAİZ SATIN İÇ BORSA TOPLAMTOPLAM
DÖVİZ İHRAÇCI VADE BİRİM ALIŞ REPO TEMİNAT NET DÖNÜŞ GÜNLÜK BR GRUP
CCC TL ÜÇÜNCÜ 50.000,00 41,000000 20/10/26 80100511 40,000000 2.000.000,00 40,00 20,00 20,00
HOLDİNG TRECCCCC0035
GRUP TOPLAMI 459.000,00 4.900.000,00 98,00 49,00 49,00
Hisse Yabancı
XYZ US EQUITY USD EXAMPLE US0000000013 100,00 10,000000 07/11/25 12,000000 60.000,00 100,00 0,60 0,60
INC
GRUP TOPLAMI 100,00 60.000,00 100,00 0,60 0,60
DİĞER
Y.Fonu Türk
ZZZ TL ÖRNEK 28.000,00 0,173292 05/10/26 0,181833 5.249,38 46,40 7,88 7,90
GRUP TOPLAMI 28.000,00 5.249,38 100,00 7,88 7,90
FON PORTFÖY DEĞERİ 10.050.000,00 100,00
IV-FON TOPLAM DEĞERİ TABLOSU
"""

SECOND = """TS2 FON EKİM 2026 AYLIK PORTFÖY DAĞILIM RAPORU
1- FONU TANITICI BİLGİLER
A. FONUN ADI : TS2-DENEME PORTFÖY İKİNCİ HİSSE SENEDİ FONU
B. KURUCUNUN : FAOtaN P)ortföy Yönetimi A.Ş.
C. YÖNETİCİ UNVANI : Deneme Portföy Yönetimi A.Ş.
D. FON TUTAR : 150,000,000.00
E. TOPLAM DEĞER/NET VARLIK : 20,000,000.00
F. KATILMA PAYI : 400,000.00
G. FONUN KURULUŞ : 01.11.2012
H. FONUN SÜRESİ : SÜRESİZ
2- FONUN PERFORMANSINA İLİŞKİN BİLGİLER
A. AY SONU KATILMA PAYI FİYATI : 50.000000
B. ÖNCEKİ AY KATILMA PAYI FİYATI : 54.000000
C. AYLIK KATILMA PAYI FİYATI ARTIŞ : -7.41%
D. YILBAŞINA GÖRE FİYAT ARTIŞ ORANI : 4.01%
E. YILLIK KATILMA PAYI FİYATI ARTIŞ : 5.38%
F. AYLIK ORTALAMA PORTFÖYDEKİ MENKUL KIYMETLER YÜZDESİ
Hisse : 87.87%
Varant : 0.00%
Finansman :
Devlet Tahvili : 4.00%
G. AYLIK ORTALAMA TEDAVÜL ORANI : 2.42%
S. KATILMA PAYI İHRAÇLARINDAN KAYNAKLANAN NAKİT GİRİŞLERİ : 1,500,000.25
T. KATILMA PAYI İADELERİNDEN KAYNAKLANAN NAKİT ÇIKIŞLARI : 700,000.00
3- FON PORTFÖY DEĞERİ TABLOSU
MENKUL CİN FAİZ ME NOMİNAL ALIŞ SATIN ALIM
A) HİSSE
TRYBİRİNCİ SANAYİ 0 AAAAA 0.00 0 100,000.00 19.55 12.10.2026 0.00 0.00 1 5.43 1,543,000.00 8.30% 7.70% 7.72
VE TİCARET A.Ş
TRY İKİNCİ GYO A.Ş. 0 BBBBB 0.00 0 150,000.00 66.83 21.10.2026 0.00 0.00 6 0.90 9,135,000.00 49.20% 45.60% 45.68
TOPLAM 250,000.00 10,678,000.00
B) DEVLET TAHVİLİ
TRY HAZİNE 0 TRT010128 0.00 0 100,000.00 95.00 21.10.2026 0.00 0.00 9 6.00 800,000.00 4.00% 4.00% 4.00
FON PORTFÖY DEĞERİ : 20,100,000.00
"""


def settings(tmp_path):
    return replace(get_settings(), funds_db_path=str(tmp_path / "funds.db"))


@pytest.fixture(autouse=True)
def no_market(monkeypatch):
    """Stored reports are read here without the market's closing prices, unless a test brings its own."""
    monkeypatch.setattr(funds, "market_closes", lambda settings: None)


def test_numbers_fold_and_pdf_wrapper():
    assert funds.number("1.234.567,89") == 1234567.89
    assert funds.number("-50.000,00") == -50000.0
    assert funds.number("0,25") == 0.25
    assert funds.number("0.00") == 0.0                       # the odd English-style zero in the custodian layout
    assert funds.number("05/10/26") is None and funds.number("") is None and funds.number(None) is None
    text = "Şemsiye İÇ ığüşöç"
    assert funds.fold(text) == "SEMSIYE IC IGUSOC" and len(funds.fold(text)) == len(text)
    assert funds.unwrap_pdf(b"\xac\xed\x00\x05ur\x00\x02[B" + b"%PDF-1.7 body") == b"%PDF-1.7 body"
    with pytest.raises(ValueError):
        funds.unwrap_pdf(b"<html>Ek Dosya Yok</html>")


def test_custodian_layout_is_read_with_wrapped_lines_and_netted_lots():
    p = funds.parse_report(CUSTODIAN)
    assert (p["code"], p["period"], p["period_end"], p["period_kind"]) == ("TST", "2026-10", "2026-10-31", "month")
    assert p["name"] == "ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE SENEDİ YOĞUN FON)"      # wrapped over two lines
    assert p["founder"] == "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."                                          # value on the next line
    assert p["manager"] == "ÖRNEK PORTFÖY YÖNETİMİ A.Ş." and p["inception"] == "08 Nisan 2025"
    assert (p["nav"], p["units"], p["price"], p["prev_price"]) == (10_000_000.0, 4_000_000.0, 2.5, 2.75)
    assert (p["r_period"], p["r_ytd"], p["r_1y"]) == (-9.09, 12.5, 20.0)
    assert (p["inflow"], p["outflow"], p["portfolio_value"]) == (150_000.0, 420_500.5, 10_050_000.0)
    # the class list has its own "g-)" item: it must not be taken for section "G-)"; zero classes are dropped
    assert p["assets"] == {"Hisse Senedi": 88.5, "Yatırım Fonu": 6.25, "Repo-Trepo": 5.25}
    held = {(h["kind"], h["symbol"]): h for h in p["holdings"]}
    assert set(held) == {("tr", "AAAAA"), ("tr", "BBBBB"), ("tr", "CCC"), ("foreign", "XYZ")}        # the fund line "ZZZ" is not a share; "XYZ US EQUITY" is the ticker XYZ
    a = held[("tr", "AAAAA")]                                # two lines of the same share, one of them a sale: netted
    assert (a["nominal"], a["value"], a["pct_portfolio"], a["pct_total"]) == (9000.0, 900_000.0, 9.0, 9.0)
    assert a["isin"] == "TREAAAAA0011"                       # printed on the wrapped line under the row
    assert held[("tr", "BBBBB")]["isin"] == "TREBBBBB0027" and held[("tr", "BBBBB")]["nominal"] == 400_000.0
    assert held[("tr", "CCC")]["value"] == 2_000_000.0       # the row after the page break and its repeated headers
    assert held[("foreign", "XYZ")]["pct_total"] == 0.6 and held[("foreign", "XYZ")]["isin"] == "US0000000013"
    assert [h["symbol"] for h in p["holdings"]][0] in ("BBBBB", "CCC")      # largest first


def test_weekly_header_lost_label_and_a_leading_page():
    weekly = (CUSTODIAN.replace("Ekim-2026", "26/10/2026 - 30/10/2026")
              .replace("A-)Ay Sonu Pay Fiyatı (TL)", "A-)Haftalık Pay Fiyatı (TL)").replace("B-)Önceki Ay Pay Fiyatı (TL)", "B-)Önceki Hafta Pay Fiyatı (TL)")
              .replace("C-)Aylık Pay Fiyatı Artış Oranı (TL)", "C-)Haftalik Pay Fiyatı Artış Oranı (TL)")
              .replace("İ-)Katılma Payı İadelerinden Kaynaklanan Nakit Çıkışları (TL) : 420.500,50", ": 420.500,50"))
    p = funds.parse_report(weekly)
    assert (p["period"], p["period_end"], p["period_kind"]) == ("2026-10", "2026-10-30", "week")       # hedge funds report by the week
    assert (p["price"], p["prev_price"], p["r_period"]) == (2.5, 2.75, -9.09)
    assert p["outflow"] == 420_500.5                          # the label was lost in extraction, the value line stayed
    # a file that opens with another page: the report starts at its title
    p2 = funds.parse_report("IX-PORTFÖYE ALIŞLAR\nİşlem Tarihi Menkul Kıymet\n05/10/26 AAAAA\n" + CUSTODIAN)
    assert p2["code"] == "TST" and len(p2["holdings"]) == 4
    # the code followed by a space instead of a dash
    p3 = funds.parse_report(CUSTODIAN.replace("TST-ÖRNEK", "TST ÖRNEK"))
    assert p3["code"] == "TST" and p3["name"].startswith("ÖRNEK PORTFÖY")
    with pytest.raises(ValueError):
        funds.parse_report("YAPI KREDİ PORTFÖY YÖNETİMİ A.Ş.\n" + "bir satır\n" * 12)
    with pytest.raises(ValueError):
        funds.parse_report("kısa")


def test_second_layout_is_read():
    p = funds.parse_report(SECOND)
    assert (p["code"], p["period"], p["period_end"], p["period_kind"]) == ("TS2", "2026-10", "2026-10-31", "month")
    assert p["name"] == "DENEME PORTFÖY İKİNCİ HİSSE SENEDİ FONU"
    assert p["manager"] == "Deneme Portföy Yönetimi A.Ş."
    assert p["founder"] == p["manager"]                      # the founder line is garbled in print: the manager stands in
    assert (p["nav"], p["units"], p["price"], p["prev_price"]) == (20_000_000.0, 400_000.0, 50.0, 54.0)
    assert (p["r_period"], p["r_ytd"], p["r_1y"]) == (-7.41, 4.01, 5.38)
    assert (p["inflow"], p["outflow"], p["portfolio_value"]) == (1_500_000.25, 700_000.0, 20_100_000.0)
    assert p["assets"] == {"Hisse": 87.87, "Devlet Tahvili": 4.0}
    held = {h["symbol"]: h for h in p["holdings"]}
    assert set(held) == {"AAAAA", "BBBBB"}                   # the bond section is not read as shares
    assert (held["AAAAA"]["nominal"], held["AAAAA"]["value"], held["AAAAA"]["pct_total"]) == (100_000.0, 1_543_000.0, 7.72)
    assert held["BBBBB"]["pct_portfolio"] == 45.6 and held["BBBBB"]["kind"] == "tr"
    # the title is recognised with the typo some files carry
    assert funds.parse_report(SECOND.replace("PORTFÖY DAĞILIM RAPORU", "POTRFÖY DAĞILIM RAPORU"))["code"] == "TS2"


THIRD = """YATIRIM FONLARI PORTFÖY DAĞILIM RAPORU
Rapor Dönemi 26/10/2026-30/10/2026
I- FONU TANITICI BİLGİLER
A. FONUN ADI: ÜÇÜNCÜ PORTFÖY 1.HİSSE SENEDİ SERBEST FONU (HİSSE YOĞUN FON)
B. KURUCUNUN ÜNVANI: ÜÇÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
C. YÖNETİCİNİN ÜNVANI: ÜÇÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
Ç. FON TUTARI: (TL) 100,000,000.00
D. TOPLAM DEĞER: (TL) 1,806,663,548.83
E. KATILMA PAYI SAYISI : 529,052,500
F. FONUN KURULUŞ TARİHİ: 06/03/2023
G. FONUN SÜRESİ: SÜRESİZ
II-FONUN PERFORMANS BİLGİLERİ TL
A. HAFTA SONU KATILMA PAYI FİYATI: 3.414904
B. ÖNCEKİ HAFTA KATILMA PAYI FİYATI: 3.525894
C.HAFTALIK KATILMA PAYI FİYATI ARTIŞ ORANI: -3.15%
Ç.YILBAŞINA GÖRE FİYAT ARTIŞ ORANI: 3.66%
D.YILLIK KATILMA PAYI FİYAT ARTIŞ ORANI: 6.05%
E. HAFTALIK ORTALAMA PORTFÖYDEKİ
MENKUL KIYMETLER YÜZDESİ
YATIRIM FONU 1.45%
TERS REPO 5.48%
PAY 80.40%
F. HAFTALIK ORTALAMA TEDAVÜL ORANI: 5.29%
H. KATILMA PAYI İHRÇ. NAKİT GİRİŞLERİ: 318,737.36
I. KATILMA PAYI İADE. NAKİT ÇIKIŞLARI: 23,782,805.74
III-FON PORTFÖY DEĞERİ TABLOSU
Sermaye Piyasası Aracı İhraççı Kurum Vade ISIN Kodu Nom. Faiz Oran Toplam Değer Grup%Toplam%
A.PAY
AAAAA.E BİRİNCİ SANAYİ A.Ş TRAAAAAA91N6 0.00% 0 100,000.00 67.70 01.10.2026 0.00% 0 0.00 60.90 6,090,000.00 0.42% 0.34%
AAAAA.E BİRİNCİ SANAYİ A.Ş TRAAAAAA91N6 0.00% 0 250,000.00 73.47 04.05.2026 0.00% 0 0.00 60.90 15,225,000.00 1.04% 0.84%
BBBBB.E İKİNCİ ENERJİ ÜRETİM A.Ş. TREBBBBB0011 0.00% 0 37,656.00 93.93 10.08.2026 0.00% 0 0.00 60.60 2,281,953.60 0.16% 0.13%
B.TERS REPO
TRT010128T11 HAZİNE TRT010128T11 45.00% 0 100,000.00 100.00 30.10.2026 0.00% 0 0.00 100.00 100,000.00 100.00% 5.48%
"""

FOURTH = """DÖRDÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
Dördüncü Portföy İnşaat Sektörü Hisse Senedi Serbest (TL) Fon (Hisse Senedi Yoğun Fon)
26.10.2026 - 30.10.2026PORTFÖY DAĞILIM RAPORUDUR.
I- FONU TANITICI BİLGİLER
A. FONUN ADI : Dördüncü Portföy İnşaat Sektörü Hisse Senedi Serbest (TL) Fon (Hisse Senedi Yoğun Fon)
B. KURUCUNUN UNVANI : DÖRDÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
C. YÖNETİCİNİN UNVANI : DÖRDÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
Ç. TOPLAM DEĞER/NET : 41,787,700.83
VARLIK DEĞERİ
D. KATILMA PAYI SAYISI : 34,737,465.00
E. FONUN KURULUŞ TARİHİ : 13.02.2025
F. FONUN SÜRESİ : Süresiz
II- FONUN PERFORMANSINA TL
İLİŞKİN BİLGİLER
A. DÖNEM SONU KATILMA : 1.202958
PAYI FİYATI
B. ÖNCEKİ DÖNEM : 1.231857
KATILMA PAYI FİYATI
C. DÖNEMSEL KATILMA : -2.35%
PAYI FİYATI ARTIŞ ORANI
Ç. YILBAŞINA GÖRE FİYAT : -2.10%
ARTIŞ ORANI
D. YILLIK KATILMA PAYI : -3.01%
FİYATI ARTIŞ ORANI
E. DÖNEMSEL ORTALAMA
PORTFÖYDEKİ
MENKUL KIYMETLER :
YÜZDESİ
Hisse Senedi 87.25%
Yatırım Fonu Katılma Payı 12.45%
F. DÖNEMSEL ORTALAMA : 0.00%
PORTFÖY DEVİR HIZI
Ğ. KATILMA PAYI : 1,710.83
İHRAÇLARINDAN
KAYNAKLANAN NAKİT
GİRİŞLERİ
H. KATILMA PAYI : 32,116.99
İADELERİNDEN
KAYNAKLANAN NAKİT
ÇIKIŞLARI
III- FON PORTFÖY DEĞERİ : bold
TABLOSU
Isin Kodu Vade İhraçcı Nominal Değeri Rayiç Değeri % bold bold bold
A) HİSSE SENETLERİ :
AAAAA TRAAAAAA91F6 Birinci Çimento 200,000.00 2,118,000.00 5.05
BBBBB TREBBBBB0017 İkinci GMYO 240,000.00 2,095,200.00 4.99
04/11/2026 11:48:44 Sayfa 1 / 3
CCC TRECCCCC0014 Üçüncü Beton Sanayi 100,000.00 1,349,000.00 3.21
B) YATIRIM FONU KATILMA PAYLARI :
ZZZ TRYZZZZZ0012 Dördüncü Portföy Para Piyasası Fonu 1,000.00 5,200,000.00 12.45
"""


def test_third_layout_takes_its_fund_code_from_the_listing():
    with pytest.raises(ValueError, match="no fund code"):
        funds.parse_report(THIRD)
    p = funds.parse_report(THIRD, code="GBH")
    assert (p["code"], p["layout"], p["period"], p["period_end"], p["period_kind"]) == ("GBH", "third", "2026-10", "2026-10-30", "week")
    assert p["name"] == "ÜÇÜNCÜ PORTFÖY 1.HİSSE SENEDİ SERBEST FONU (HİSSE YOĞUN FON)" and p["founder"] == "ÜÇÜNCÜ PORTFÖY YÖNETİMİ A.Ş."
    assert (p["nav"], p["units"], p["price"], p["prev_price"]) == (1_806_663_548.83, 529_052_500.0, 3.414904, 3.525894)
    assert (p["r_period"], p["r_ytd"], p["r_1y"], p["inflow"], p["outflow"]) == (-3.15, 3.66, 6.05, 318_737.36, 23_782_805.74)
    assert p["assets"] == {"YATIRIM FONU": 1.45, "TERS REPO": 5.48, "PAY": 80.4}
    held = {h["symbol"]: h for h in p["holdings"]}
    assert set(held) == {"AAAAA", "BBBBB"}                   # the repo line carries no ".E" ticker
    a = held["AAAAA"]                                        # every purchase lot is a line of its own
    assert (a["nominal"], a["value"], a["pct_total"], a["pct_portfolio"], a["isin"]) == (350_000.0, 21_315_000.0, 1.18, 1.18, "TRAAAAAA91N6")
    # a month given as a date range is a monthly report
    monthly = funds.parse_report(THIRD.replace("26/10/2026-30/10/2026", "01/10/2026-31/10/2026"), code="GBH")
    assert (monthly["period_kind"], monthly["period_end"]) == ("month", "2026-10-31")


def test_fourth_layout_with_labels_wrapped_under_their_values():
    p = funds.parse_report(FOURTH, code="YHI")
    assert (p["code"], p["layout"], p["period"], p["period_end"], p["period_kind"]) == ("YHI", "fourth", "2026-10", "2026-10-30", "week")
    assert p["name"].startswith("Dördüncü Portföy İnşaat Sektörü") and p["manager"] == "DÖRDÜNCÜ PORTFÖY YÖNETİMİ A.Ş."
    assert (p["nav"], p["units"], p["price"], p["prev_price"]) == (41_787_700.83, 34_737_465.0, 1.202958, 1.231857)
    assert (p["r_period"], p["r_ytd"], p["r_1y"], p["inflow"], p["outflow"]) == (-2.35, -2.1, -3.01, 1710.83, 32_116.99)
    assert p["assets"] == {"Hisse Senedi": 87.25, "Yatırım Fonu Katılma Payı": 12.45}
    assert [(h["symbol"], h["nominal"], h["value"], h["pct_total"], h["isin"]) for h in p["holdings"]] == [
        ("AAAAA", 200_000.0, 2_118_000.0, 5.05, "TRAAAAAA91F6"), ("BBBBB", 240_000.0, 2_095_200.0, 4.99, "TREBBBBB0017"),
        ("CCC", 100_000.0, 1_349_000.0, 3.21, "TRECCCCC0014")]          # the page footer between rows and the fund section are skipped
    with pytest.raises(ValueError, match="no fund code"):
        funds.parse_report(FOURTH)


def test_variants_of_the_first_two_layouts():
    # the second layout titled only with the month; percentages written "%1.31" and "-%10.02"; rows without the zero columns
    b2 = (SECOND.replace("TS2 FON EKİM 2026 AYLIK PORTFÖY DAĞILIM RAPORU", "EKİM 2026")
          .replace("A. FONUN ADI : TS2-DENEME", "A. FONUN ADI : TS2 Deneme")
          .replace("C. AYLIK KATILMA PAYI FİYATI ARTIŞ : -7.41%", "C. AYLIK KATILMA PAYI FİYATI ARTIŞ ORANI : -%7.41")
          .replace("E. YILLIK KATILMA PAYI FİYATI ARTIŞ : 5.38%", "E. YILLIK KATILMA PAYI FİYATI ARTIŞ ORANI : %5.38")
          .replace("Hisse : 87.87%", "Hisse Senedi : %87.87")
          .replace("TRYBİRİNCİ SANAYİ 0 AAAAA 0.00 0 100,000.00 19.55 12.10.2026 0.00 0.00 1 5.43 1,543,000.00 8.30% 7.70% 7.72",
                   "TRY Birinci Sanayi ve AAAAA 100,000.00 19.550000 12.10.26 15.430000 1,543,000.00 8.30% 7.70% 7.72"))
    p = funds.parse_report(b2)
    assert (p["code"], p["layout"], p["period"], p["name"]) == ("TS2", "second", "2026-10", "Deneme PORTFÖY İKİNCİ HİSSE SENEDİ FONU")
    assert (p["r_period"], p["r_1y"], p["assets"]["Hisse Senedi"]) == (-7.41, 5.38, 87.87)
    assert {h["symbol"]: h["value"] for h in p["holdings"]} == {"AAAAA": 1_543_000.0, "BBBBB": 9_135_000.0}
    assert funds.parse_report(b2, code="TS2")["code"] == "TS2"
    # a hedge fund's weekly report in the second layout: other labels, and the purchase price printed into the date
    weekly = (SECOND.replace("AYLIK PORTFÖY", "HAFTALIK PORTFÖY").replace("A. AY SONU KATILMA PAYI FİYATI", "A. HAFTALIK KATILMA PAYI FİYATI")
              .replace("B. ÖNCEKİ AY KATILMA PAYI FİYATI", "B. ÖNCEKİ HAFTA KATILMA PAYI FİYATI")
              .replace("C. AYLIK KATILMA PAYI FİYATI ARTIŞ", "C. HAFTALIK KATILMA PAYI FİYATI ARTIŞ ORANI")
              .replace("100,000.00 19.55 12.10.2026", "100,000.00 19.5512/10/2026"))
    w = funds.parse_report(weekly)
    assert (w["code"], w["period"], w["period_kind"], w["price"], w["prev_price"], w["r_period"]) == ("TS2", "2026-10", "week", 50.0, 54.0, -7.41)
    assert {h["symbol"]: h["nominal"] for h in w["holdings"]} == {"AAAAA": 100_000.0, "BBBBB": 150_000.0}
    # a variant that passes the label test but prints its rows some other way is unread, not a fund without shares
    with pytest.raises(ValueError, match="add up to 0.00, the report's total for them is 10,678,000.00"):
        funds.parse_report(SECOND.replace(" 0 AAAAA 0.00 0 ", " AAAAA; ").replace(" 0 BBBBB 0.00 0 ", " BBBBB; ").replace("12.10.2026", "-").replace("21.10.2026", "-"))
    with pytest.raises(ValueError, match="net asset value"):
        funds.parse_report(SECOND.replace("E. TOPLAM DEĞER/NET VARLIK : 20,000,000.00", "E. TOPLAM DEĞER/NET VARLIK :"))

    # the custodian's layout printed with English numbers, the month name garbled ("E-2026"): the listing gives the month
    eng = CUSTODIAN.replace("Ekim-2026", "E-2026")
    for tr, en in (("10.000,00 95,500000 05/10/26 80100517 100,000000 1.000.000,00 20,00 10,00 10,00", "10,000.00 95.500000 05/10/26 80100517 100.000000 1,000,000.00 20.00 10.00 10.00"),
                   ("-1.000,00 95,500000 30/10/26 80100517 100,000000 -100.000,00 -2,00 -1,00 -1,00", "-1,000.00 95.500000 30/10/26 80100517 100.000000 -100,000.00 -2.00 -1.00 -1.00"),
                   ("10.000.000,00", "10,000,000.00"), ("4.000.000,000", "4,000,000.000"), ("2,500000", "2.500000"), ("2,750000", "2.750000"),
                   ("-9,09", "-9.09"), ("12,50", "12.50"), (": 20,00", ": 20.00"), ("150.000,00", "150,000.00"), ("420.500,50", "420,500.50")):
        assert tr in eng
        eng = eng.replace(tr, en)
    with pytest.raises(ValueError, match="no period"):
        funds.parse_report(eng)
    p = funds.parse_report(eng, period="2026-10")
    assert (p["period"], p["period_end"], p["nav"], p["units"], p["price"], p["r_period"], p["inflow"]) == ("2026-10", "2026-10-31", 1e7, 4e6, 2.5, -9.09, 150_000.0)
    assert {h["symbol"]: (h["nominal"], h["value"]) for h in p["holdings"] if h["symbol"] == "AAAAA"} == {"AAAAA": (9000.0, 900_000.0)}
    # the weekly period line with dots and words after it
    dotted = funds.parse_report(CUSTODIAN.replace("Ekim-2026", "26.10.2026-30.10.2026 Tarihleri Arası Portföy Dağılım Raporu"))
    assert (dotted["period_end"], dotted["period_kind"]) == ("2026-10-30", "week")
    assert funds.en_number("-%10.02") == -10.02 and funds.en_number("1,543,000.00") == 1_543_000.0 and funds.en_number("12.10.2026") is None


def test_print_oddities_of_the_header_block():
    from finsent import fund_reports

    # a font map that prints İ, Ş and ş as letters Turkish does not have: the report reads the same
    garbled = CUSTODIAN.replace("İ", "Ġ").replace("Ş", "ġ").replace("ş", "Ģ")
    assert garbled != CUSTODIAN and funds.parse_report(garbled) == funds.parse_report(CUSTODIAN)
    # the fund code printed in brackets before the name
    named = funds.parse_report(SECOND.replace("A. FONUN ADI : TS2-DENEME", "A. FONUN ADI : (TS2) DENEME"))
    assert named["name"] == funds.parse_report(SECOND)["name"] and not named["name"].startswith("(")
    # a label whose value runs on into the rest of the page has no value
    raw = "C-)Yöneticinin Unvanı : " + "başka bir sütunun metni " * 12 + "\nD-)Toplam Değer : 1"
    assert fund_reports._between(raw, fund_reports.fold(raw), r"C-\)YONETICININ UNVANI", r"\n\s*D-\)") == ""
    short = "C-)Yöneticinin Unvanı : ÖRNEK PORTFÖY\nYÖNETİMİ A.Ş.\nD-)Toplam Değer : 1"
    assert fund_reports._between(short, fund_reports.fold(short), r"C-\)YONETICININ UNVANI", r"\n\s*D-\)") == "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."


def test_company_lines_are_cleaned_and_one_spelling_is_shown_per_company():
    clean = funds.clean_company
    assert clean("AKPORTFÖY YÖNETİMİ A.Ş.") == "AK PORTFÖY YÖNETİMİ A.Ş."                                # printed as one word
    assert clean("SENEDİ YOĞUN FON) INVEO PORTFÖY YÖNETİMİ A.Ş.") == "INVEO PORTFÖY YÖNETİMİ A.Ş."       # the end of the wrapped fund name
    # the company's own name stays as printed (in capitals); the generic words after it get one spelling
    for printed, shown in (("OYAK PORTFÖY YÖNETİMİ .AŞ.", "OYAK PORTFÖY YÖNETİMİ A.Ş."), ("KARE PORTFÖY YÖNETİMİ A.S", "KARE PORTFÖY YÖNETİMİ A.Ş."),
                           ("TERA PORTFOY YÖNETİMİ A.Ş.", "TERA PORTFÖY YÖNETİMİ A.Ş."), ("Tera Portföy A.Ş", "TERA PORTFÖY A.Ş."),
                           ("AKTİF PORTFÖY YÖNETİMİ AŞ", "AKTİF PORTFÖY YÖNETİMİ A.Ş."), ("AKTIF PORTFOY YONETIMI A.S.", "AKTIF PORTFÖY YÖNETİMİ A.Ş."),
                           ("İstanbul Portföy Yönetim A.Ş.", "İSTANBUL PORTFÖY YÖNETİMİ A.Ş."), ("Deniz Portföy Yönetimi A.Ş.", "DENİZ PORTFÖY YÖNETİMİ A.Ş."),
                           ("ÖRNEK PORTFÖY YÖNETİMİ ANONİM ŞİRKETİ", "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."), ("Ak Portföy Yönetimi", "AK PORTFÖY YÖNETİMİ"),
                           ("FONMAP PORTFÖY", "FONMAP PORTFÖY"), ("MARMARA CAPİTAL PYŞ", "MARMARA CAPİTAL PYŞ"),
                           ("RE-PIE PORTFÖY YÖNETİMİ A.Ş.", "RE-PIE PORTFÖY YÖNETİMİ A.Ş.")):
        assert clean(printed) == shown, printed
    for not_a_company in ("INFINA A.Ş.", "İŞ PORTFÖY TAŞIMACILIK DEĞİŞKEN FON", "", None, "PORTFÖY YÖNETİMİ A.Ş.",
                          "D-)Toplam Değer/Net Varlık Değeri AKTIF PORTFÖY YÖNETİMİ AŞ : E-) Katılma Payı Sayısı"):
        assert clean(not_a_company) is None
    assert funds.founder_key("MARMARA CAPİTAL PYŞ") == "marmara-capital" == funds.founder_key("MARMARA CAPİTAL PORTFÖY YÖNETİM A.Ş.")
    assert funds.company_from_name("V PORTFÖY BİRİNCİ DEĞİŞKEN FON") == "V PORTFÖY"

    names = ["AK PORTFÖY BİRİNCİ FON", "AK PORTFÖY İKİNCİ FON", "AK PORTFÖY ÜÇÜNCÜ FON", "AK PORTFÖY DÖRDÜNCÜ FON", "TERA PORTFÖY BİRİNCİ SERBEST FON",
             "TEB PORTFÖY ONDOKUZUNCU SERBEST FON", "İŞ PORTFÖY HAVACILIK FONU", "ADSIZ FON", "ÖZEL FON"]
    lines = ["AK PORTFÖY YÖNETİMİ A.Ş.", "AKPORTFÖY YÖNETİMİ A.Ş.", "AK PORTFÖY A.Ş", None, None,
             "ICBC TURKEY PORTFOY YONETIMI A.Ş.", "İŞ PORTFÖY TAŞIMACILIK DEĞİŞKEN FON", float("nan"), "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."]
    shown, keys = funds.company_columns(names, lines)
    # the name decides the company; a fund whose name does not say takes its report's
    assert keys == ["ak", "ak", "ak", "ak", "tera", "teb", "is", None, "ornek"]
    # the legal name most reports print, for every fund of the company, also the one without a report
    assert shown[:4] == ["AK PORTFÖY YÖNETİMİ A.Ş."] * 4
    assert shown[4:] == ["TERA PORTFÖY", "TEB PORTFÖY", "İŞ PORTFÖY", None, "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."]


def listing(idx, code, title, period, published):
    return {"disclosureIndex": idx, "fundCode": code, "kapTitle": title, "year": 2026, "period": period, "publishDate": published,
            "subject": "Portföy Dağılım Raporu"}


def test_plan_takes_the_newest_report_the_closing_week_and_orders_by_relevance(tmp_path):
    conn = funds.connect(settings(tmp_path))
    rows = [
        listing(10, "HS1", "ÖRNEK PORTFÖY HİSSE SENEDİ FONU", 10, "03.11.2026 10:00:00"),
        listing(11, "HS1", "ÖRNEK PORTFÖY HİSSE SENEDİ FONU", 10, "05.11.2026 10:00:00"),          # a correction: the newer one wins
        listing(12, "PP1", "ÖRNEK PORTFÖY PARA PİYASASI (TL) FONU", 10, "03.11.2026 10:00:00"),
        listing(13, "DG1", "ÖRNEK PORTFÖY DEĞİŞKEN FON", 10, "04.11.2026 10:00:00"),
        listing(14, "SR1", "ÖRNEK PORTFÖY BİRİNCİ SERBEST FON", 43, "04.11.2026 10:00:00"),        # week that closes October
        listing(15, "SR2", "ÖRNEK PORTFÖY İKİNCİ SERBEST FON", 43, "05.11.2026 10:00:00"),
        listing(16, "SR1", "ÖRNEK PORTFÖY BİRİNCİ SERBEST FON", 44, "11.11.2026 10:00:00"),        # first week of November
        listing(17, "SR3", "ÖRNEK PORTFÖY SERBEST (DÖVİZ) FON", 43, "04.11.2026 10:00:00"),
        listing(18, "OLD", "ÖRNEK PORTFÖY HİSSE SENEDİ FONU", 9, "06.10.2026 10:00:00"),           # September's report
        {"disclosureIndex": 19, "fundCode": "XX", "kapTitle": "bad code", "year": 2026, "period": 10, "publishDate": "03.11.2026 10:00:00"},
    ]
    assert funds.record_listing(conn, rows) == 9             # the row with a bad fund code is dropped
    assert funds.record_listing(conn, rows) == 0             # listing again adds nothing
    assert funds.plan(conn, "2026-10") == [(11, "HS1"), (13, "DG1"), (14, "SR1"), (15, "SR2")]
    assert {c for _, c in funds.plan(conn, "2026-10", everything=True)} == {"HS1", "DG1", "SR1", "SR2", "PP1", "SR3"}
    assert funds.plan(conn, "2026-10", limit=2) == [(11, "HS1"), (13, "DG1")]
    conn.execute("INSERT INTO raw (idx, file_name, pdf, fetched_at) VALUES (11, 'x.pdf', x'00', 'now')")
    conn.execute("INSERT INTO failed (idx, reason, at) VALUES (14, 'no PDF attachment', 'now')")
    assert funds.plan(conn, "2026-10") == [(13, "DG1"), (15, "SR2")]          # stored and unreadable ones are not asked again
    # why each fund that filed has no portfolio yet; a fund that is not in the answer filed nothing for the month
    assert funds.report_status(conn, "2026-10") == {"HS1": "unread", "SR1": "no_file", "DG1": "pending", "SR2": "pending",
                                                    "PP1": "skipped", "SR3": "skipped"}
    conn.execute("INSERT INTO report (code, period, idx) VALUES ('HS1', '2026-10', 11)")
    assert "HS1" not in funds.report_status(conn, "2026-10") and funds.report_status(conn, "2026-07") is None     # no listing: nothing to say
    # a week number below 13 is not a month: February's weekly filings are not May's reports
    funds.record_listing(conn, [listing(30, "SR9", "ÖRNEK PORTFÖY DOKUZUNCU SERBEST FON", 5, "08.02.2026 10:00:00")])
    assert funds.plan(conn, "2026-05") == [] and funds.period_disclosures(conn, "2026-05") == []
    assert funds.listing_window("2026-12") == (date(2026, 12, 26), date(2027, 1, 14))      # from the day after the last full week
    assert funds.is_equity_fund("X PORTFÖY ALTIN FONU") is False and funds.is_equity_fund("X PORTFÖY KATILIM FONU") is True
    conn.close()


class FakeKap:
    def __init__(self, files, notes=None):
        self.files, self.asked, self.notes = files, [], notes or {}

    def detail(self, idx):
        self.asked.append(idx)
        return ([{"objId": f"obj{idx}", "fileName": f"{idx}.pdf"}] if self.files.get(idx) is not None else []), self.notes.get(idx, "")

    def download(self, obj_id):
        return self.files[int(obj_id[3:])]


def test_fetch_stores_reports_and_survives_bad_ones(tmp_path, monkeypatch):
    s = settings(tmp_path)
    texts = {b"pdf-a": CUSTODIAN, b"pdf-b": SECOND, b"pdf-junk": "YAPI KREDİ PORTFÖY\n" + "satır\n" * 12}
    monkeypatch.setattr(funds, "pdf_text", lambda pdf: texts[pdf])
    kap = FakeKap({1: b"pdf-a", 2: b"pdf-b", 3: None, 4: b"pdf-junk", 5: b"pdf-a"})
    out = funds.fetch_reports(s, [(1, "TST"), (2, "TS2"), (3, "NOP"), (4, "JNK"), (5, "ZZZ")], kap=kap)
    assert out["stored"] == 2 and out["failed"] == 3 and kap.asked == [1, 2, 3, 4, 5]
    with funds.connect(s, readonly=True) as conn:
        assert [r[0] for r in conn.execute("SELECT code FROM report ORDER BY code")] == ["TS2", "TST"]
        assert conn.execute("SELECT COUNT(*) FROM holding WHERE code = 'TST'").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM raw").fetchone()[0] == 4            # every downloaded file is kept, readable or not
        reasons = dict(conn.execute("SELECT idx, reason FROM failed"))
    assert "no PDF attachment" in reasons[3] and "layout" in reasons[4] and "listing said ZZZ" in reasons[5]
    st = funds.status(s)
    assert (st["reports"], st["funds"], st["failed"], st["periods"]) == (2, 2, 3, ["2026-10"])
    # a better parser later: the kept texts are read again (no PDF is opened twice), the report without a file stays marked
    real = funds.parse_report
    better = lambda text, **kw: real(CUSTODIAN.replace("TST-", "JNK-") if text.startswith("YAPI KREDİ") else text, **kw)  # noqa: E731

    def no_pdf(pdf):
        raise AssertionError("the text of a stored report is kept; the PDF is not read again")

    monkeypatch.setattr(funds, "parse_report", better)
    monkeypatch.setattr(funds, "pdf_text", no_pdf)
    # a dry run says what the rewrite would change and leaves the store as it was
    assert funds.reparse(s, dry_run=True) == {"parsed": 4, "failed": 0, "dry_run": True,
                                              "would": {"change": {}, "add": {"2026-10": ["JNK"]}, "drop": {}}}
    with funds.connect(s, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM report").fetchone()[0] == 2 and conn.execute("SELECT COUNT(*) FROM failed").fetchone()[0] == 3
    assert funds.reparse(s, only_unread=True) == {"parsed": 2, "failed": 0}           # the two files that could not be read
    assert funds.reparse(s) == {"parsed": 4, "failed": 0}
    with funds.connect(s, readonly=True) as conn:
        assert [r[0] for r in conn.execute("SELECT idx FROM failed")] == [3]
        assert conn.execute("SELECT COUNT(*) FROM report").fetchone()[0] == 3
    monkeypatch.setattr(funds, "parse_report", real)
    # ... and a stricter parser later: what the laxer one took from a file this one rejects is removed with it
    assert funds.reparse(s, dry_run=True)["would"] == {"change": {}, "add": {}, "drop": {"2026-10": ["JNK"]}}
    assert funds.reparse(s) == {"parsed": 3, "failed": 1}
    with funds.connect(s, readonly=True) as conn:
        assert [r[0] for r in conn.execute("SELECT code FROM report ORDER BY code")] == ["TS2", "TST"]
        assert conn.execute("SELECT COUNT(*) FROM holding WHERE code = 'JNK'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM asset WHERE code = 'JNK'").fetchone()[0] == 0
        assert sorted(r[0] for r in conn.execute("SELECT idx FROM failed")) == [3, 4]
        assert conn.execute("SELECT COUNT(*) FROM holding WHERE code = 'TST'").fetchone()[0] == 4      # the others are as they were
    monkeypatch.setattr(funds, "pdf_text", lambda pdf: texts[pdf])

    class Limited(FakeKap):
        def detail(self, idx):
            raise funds.KapRateLimited("429")

    assert funds.fetch_reports(s, [(9, "AAA")], kap=Limited({}))["stored"] == 0       # stops, does not raise

    # one company's funds sit together in the plan and share a layout: a long run of unreadable files does not stop the run
    texts[b"pdf-other"] = "BAŞKA ŞABLON PORTFÖY\n" + "satır\n" * 12
    texts[b"pdf-last"] = CUSTODIAN.replace("TST-", "LST-")
    run = [(i, "OTH") for i in range(20, 34)] + [(40, "LST")]
    out = funds.fetch_reports(s, run, kap=FakeKap({**{i: b"pdf-other" for i in range(20, 34)}, 40: b"pdf-last"}))
    assert (out["stored"], out["failed"]) == (1, 14)

    class Down(FakeKap):
        def download(self, obj_id):
            raise ConnectionError("connection reset")

    down = Down({i: b"x" for i in range(50, 70)})
    out = funds.fetch_reports(s, [(i, "AAA") for i in range(50, 70)], kap=down, max_consecutive_failures=3)
    assert out["stored"] == 0 and down.asked == [50, 51, 52]                          # downloads that keep failing do stop it
    with funds.connect(s, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM failed WHERE idx >= 50").fetchone()[0] == 0     # nothing recorded: the next run asks again


def test_a_later_week_of_the_same_month_is_kept(tmp_path):
    conn = funds.connect(settings(tmp_path))
    late = funds.parse_report(CUSTODIAN.replace("Ekim-2026", "26/10/2026 - 30/10/2026"))
    early = funds.parse_report(CUSTODIAN.replace("Ekim-2026", "19/10/2026 - 23/10/2026").replace("10.000.000,00", "9.000.000,00"))
    funds.store_report(conn, 2, late)
    funds.store_report(conn, 1, early)                       # arrives second, covers an earlier week: ignored
    assert conn.execute("SELECT idx, period_end, nav FROM report").fetchall() == [(2, "2026-10-30", 10_000_000.0)]
    funds.store_report(conn, 3, funds.parse_report(CUSTODIAN))                        # the month-end report replaces the week
    assert conn.execute("SELECT idx, period_end FROM report").fetchall() == [(3, "2026-10-31")]
    conn.close()


def test_tefas_returns_page_is_read_from_its_html():
    payload = ('{"columns":{"fonKodu":"Fon Kodu"},"rows":[{"fonKodu":"AAA","fonUnvan":"ÖRNEK HİSSE SENEDİ FONU","fonTurAciklama":"Hisse Senedi Şemsiye Fonu",'
               '"tefasDurum":true,"getiri1a":-2.5,"getiri3a":-16.6,"getiri6a":-9.8,"getiri1y":15.3,"getiriyb":11.5,"getiri3y":121.5,"getiri5y":null,'
               '"getiriOrani":null,"riskDegeri":"6"},{"fonKodu":"BBB","fonUnvan":"ÖRNEK SERBEST FON","fonTurAciklama":"Serbest Şemsiye Fonu","tefasDurum":false,'
               '"getiri1a":1.2,"getiri3a":null,"getiri6a":null,"getiri1y":null,"getiriyb":null,"getiri3y":null,"getiri5y":null,"getiriOrani":null,"riskDegeri":"-"},'
               '{"fonKodu":"AAA","fonUnvan":"tekrar","getiri1a":9}],"profil":{"fonKodu":"CCC","fonUnvan":"getirisi olmayan nesne"}}')
    import json
    html = f'<html><script>self.__next_f.push([1,{json.dumps(payload)}])</script></html>'
    rows = funds.parse_tefas_returns(html)
    assert [r["code"] for r in rows] == ["AAA", "BBB"]       # duplicates and objects without returns are skipped
    a, b = rows
    assert (a["umbrella"], a["r1m"], a["r1y"], a["r5y"], a["risk"], a["status"]) == ("Hisse Senedi Şemsiye Fonu", -2.5, 15.3, None, 6, "tefas")
    assert (b["risk"], b["status"], b["r3m"]) == (None, "", None)
    assert funds.parse_tefas_returns("<html>nothing here</html>") == []


def test_look_through_figures():
    assert funds.founder_key("AZİMUT PORTFÖY YÖNETİMİ A.Ş.") == "azimut"
    assert funds.founder_key("AKPORTFÖY YÖNETİMİ A.Ş.") == "ak" == funds.founder_key("Ak Portföy Yönetimi Anonim Şirketi")
    assert funds.founder_key(None) == ""
    g = pd.DataFrame([
        {"kind": "tr", "symbol": "A", "pct_total": 30.0, "days_adv": 2.0, "custody_pct": 4.0, "funds_line": 0.45},
        {"kind": "tr", "symbol": "B", "pct_total": 20.0, "days_adv": 0.5, "custody_pct": 1.0, "funds_line": 0.10},
        {"kind": "tr", "symbol": "C", "pct_total": 10.0, "days_adv": None, "custody_pct": None, "funds_line": None},
        {"kind": "tr", "symbol": "D", "pct_total": -1.0, "days_adv": 0.1, "custody_pct": 0.1, "funds_line": 0.05},      # a short line counts as nothing held
        {"kind": "foreign", "symbol": "X US", "pct_total": 5.0, "days_adv": None, "custody_pct": None, "funds_line": None},
    ])
    st = funds.fund_stats(g)
    assert (st["equity_pct"], st["foreign_pct"], st["n_stocks"], st["top1_pct"], st["top5_pct"]) == (60.0, 5.0, 3, 30.0, 60.0)
    assert st["hhi"] == pytest.approx(0.3 ** 2 + 0.2 ** 2 + 0.1 ** 2)
    assert st["liq_days"] == pytest.approx((30 * 2.0 + 20 * 0.5) / 50)                 # over the positions whose stock has a traded value
    assert (st["illiquid_pct"], st["dense_pct"], st["max_custody_pct"]) == (30.0, 30.0, 4.0)
    empty = funds.fund_stats(g[g["kind"] == "foreign"])
    assert empty["equity_pct"] == 0.0 and empty["liq_days"] is None and empty["dense_pct"] is None


def test_custody_snapshots_are_asked_only_for_held_stocks_that_lack_one(tmp_path, monkeypatch):
    from finsent import takas

    s = replace(settings(tmp_path), takas_db_path=str(tmp_path / "takas.db"))
    assert funds.fill_custody(s) == {"requested": 0}         # nothing held, no custody store
    conn = funds.connect(s)
    funds.store_report(conn, 1, funds.parse_report(CUSTODIAN))                 # holds AAAAA, BBBBB, CCC; the month ends on Saturday 2026-10-31
    conn.commit()
    conn.close()
    tc = takas.connect(s)
    snap = lambda sym, day: tc.execute("INSERT INTO snapshot VALUES (?,?,?,?,?,?,?)", (sym, day, 1.0, 1.0, 1.0, 1, "now"))  # noqa: E731
    snap("AAAAA", "2026-10-30")                              # the month-end store has this one
    snap("BBBBB", "2026-11-27")                              # known to the source, missing at the month end
    snap("OTHER", "2026-10-30")                              # not held by any fund
    snap("AAAAA", "2026-11-02")                              # a later session: the period is read against the last one up to its end
    tc.commit()                                              # CCC is not a symbol the custody source has ever returned
    asked = []
    monkeypatch.setattr(takas, "fetch_many", lambda settings, tasks: asked.append(tasks) or {"requested": len(tasks)})
    assert funds.fill_custody(s) == {"requested": 1} and asked == [[("BBBBB", date(2026, 10, 30))]]
    assert funds._custody_day(tc, date(2026, 10, 31)) == "2026-10-30" and funds._custody_day(tc, date(2026, 10, 15)) is None
    assert funds._custody_day(tc, date(2026, 11, 1)) == "2026-10-30" and funds._custody_day(tc, date(2026, 11, 25)) == "2026-11-27"
    tc.close()
    monkeypatch.setattr(takas, "backfill_running", lambda settings: True)      # one writer, one stream of requests at a time
    assert "skipped" in funds.fill_custody(s) and len(asked) == 1


def test_flow_lines_a_company_never_fills_in_are_unknown_not_zero():
    frame = pd.DataFrame([
        {"code": "AA1", "period": "2026-10", "inflow": 0.0, "outflow": 0.0},      # company A fills the lines in: a true zero
        {"code": "AA2", "period": "2026-10", "inflow": 5.0, "outflow": 0.0},
        {"code": "AA1", "period": "2026-09", "inflow": 0.0, "outflow": 0.0},      # ... but showed nothing for any fund that month
        {"code": "BB1", "period": "2026-10", "inflow": 0.0, "outflow": 0.0},      # company B leaves them at zero for every fund
        {"code": "BB2", "period": "2026-10", "inflow": 0.0, "outflow": None},
        {"code": "CC1", "period": "2026-10", "inflow": 0.0, "outflow": 0.0},      # no company known: judged on its own
        {"code": "CC2", "period": "2026-10", "inflow": 0.0, "outflow": 7.0},
        {"code": "NOR", "period": None, "inflow": None, "outflow": None},         # a fund without a report
    ])
    out = funds._unreported_flows(frame, {"AA1": "a", "AA2": "a", "BB1": "b", "BB2": "b", "CC1": None})
    got = {(r.code, r.period if isinstance(r.period, str) else None): (r.inflow, r.outflow) for r in out.itertuples()}
    assert got[("AA1", "2026-10")] == (0.0, 0.0) and got[("AA2", "2026-10")] == (5.0, 0.0) and got[("CC2", "2026-10")] == (0.0, 7.0)
    for key in (("AA1", "2026-09"), ("BB1", "2026-10"), ("BB2", "2026-10"), ("CC1", "2026-10"), ("NOR", None)):
        assert all(pd.isna(v) for v in got[key]), key
    assert frame.loc[3, "inflow"] == 0.0                     # the frame passed in is left as it was


def test_serving_frames_join_returns_and_reports():
    tef = pd.DataFrame([
        {"as_of": "2026-11-28", "code": "TST", "name": "ÖRNEK HİSSE SENEDİ FONU", "umbrella": "Hisse Senedi Şemsiye Fonu", "r1m": -2.0, "r3m": -10.0,
         "r6m": -5.0, "rytd": 8.0, "r1y": 12.0, "r3y": 90.0, "r5y": None, "risk": 6, "status": "tefas"},
        {"as_of": "2026-11-28", "code": "SRB", "name": "ÖRNEK SERBEST FON", "umbrella": "Serbest Şemsiye Fonu", "r1m": 1.0, "r3m": 2.0,
         "r6m": 3.0, "rytd": 4.0, "r1y": 20.0, "r3y": None, "r5y": None, "risk": None, "status": ""},
        {"as_of": "2026-11-28", "code": "HS2", "name": "BAŞKA HİSSE FONU", "umbrella": "Hisse Senedi Şemsiye Fonu", "r1m": -4.0, "r3m": -12.0,
         "r6m": -7.0, "rytd": 2.0, "r1y": 6.0, "r3y": 70.0, "r5y": None, "risk": 6, "status": "tefas"},
    ])
    rep = pd.DataFrame([
        {"code": "TST", "period": "2026-09", "idx": 1, "name": "rapor adı", "founder": "ÖRNEK PORTFÖY YÖNETİMİ A.Ş.", "manager": "ÖRNEK", "period_end": date(2026, 9, 30),
         "period_kind": "month", "nav": 9e6, "units": 4e6, "price": 2.75, "prev_price": 3.0, "r_period": -8.0, "r_ytd": 20.0, "r_1y": 30.0, "inflow": 0.0,
         "outflow": 0.0, "portfolio_value": 9e6, "inception": "x", "equity_pct": 80.0, "foreign_pct": 0.0, "n_stocks": 5, "top1_pct": 30.0, "top5_pct": 80.0,
         "hhi": 0.2, "liq_days": 0.4, "illiquid_pct": 0.0, "dense_pct": 0.0, "max_custody_pct": 1.0},
        {"code": "TST", "period": "2026-10", "idx": 2, "name": "rapor adı", "founder": "ÖRNEK PORTFÖY YÖNETİMİ A.Ş.", "manager": "ÖRNEK", "period_end": date(2026, 10, 31),
         "period_kind": "month", "nav": 1e7, "units": 4e6, "price": 2.5, "prev_price": 2.75, "r_period": -9.09, "r_ytd": 12.5, "r_1y": 20.0, "inflow": 1.0,
         "outflow": 2.0, "portfolio_value": 1e7, "inception": "x", "equity_pct": 49.0, "foreign_pct": 0.6, "n_stocks": 3, "top1_pct": 20.0, "top5_pct": 49.0,
         "hhi": 0.09, "liq_days": 0.3, "illiquid_pct": 0.0, "dense_pct": 20.0, "max_custody_pct": 2.5},
        {"code": "NEW", "period": "2026-10", "idx": 3, "name": "TABLODA OLMAYAN FON", "founder": None, "manager": None, "period_end": date(2026, 10, 31),
         "period_kind": "month", "nav": 5e6, "units": 1e6, "price": 5.0, "prev_price": 5.0, "r_period": 0.0, "r_ytd": 0.0, "r_1y": 0.0, "inflow": None,
         "outflow": None, "portfolio_value": 5e6, "inception": "x", "equity_pct": 0.0, "foreign_pct": 0.0, "n_stocks": 0, "top1_pct": 0.0, "top5_pct": 0.0,
         "hhi": 0.0, "liq_days": None, "illiquid_pct": None, "dense_pct": None, "max_custody_pct": None},
    ])
    hold = pd.DataFrame([{"code": "TST", "period": "2026-10", "kind": "tr", "symbol": "AAAAA", "name": None, "isin": "", "nominal": 9000.0, "value": 9e5,
                          "pct_portfolio": 9.0, "pct_total": 9.0, "adv": 3e6, "days_adv": 0.3, "custody_pct": 2.5, "funds_line_pct": 12.0},
                         {"code": "TST", "period": "2026-10", "kind": "foreign", "symbol": "X US", "name": "çok uzun bir ad " * 20, "isin": "", "nominal": 1.0,
                          "value": 1e4, "pct_portfolio": 0.1, "pct_total": 0.1, "adv": None, "days_adv": None, "custody_pct": None, "funds_line_pct": None}])
    rep.loc[rep["code"] == "NEW", "manager"] = "D-)Toplam Değer " * 30          # a run-on line: not a company, and longer than its column
    assets = pd.DataFrame([{"code": "TST", "period": "2026-10", "class": "Hisse Senedi", "pct": 88.5}])
    out = funds.serving_frames({"reports": rep, "holdings": hold, "assets": assets, "tefas": tef,
                                "status": {"period": "2026-10", "by_code": {"SRB": "no_file"}}})
    f = out["funds"].set_index("code")
    assert set(f.index) == {"TST", "SRB", "HS2", "NEW"}
    # the newest month's report: read, the reason it is not, or "nothing filed" for a fund the listing does not have
    assert list(f.loc[["TST", "NEW", "SRB", "HS2"], "report_status"]) == ["read", "read", "no_file", "not_filed"]
    assert (f.loc["TST", "period"], f.loc["TST", "nav"], f.loc["TST", "dense_pct"]) == ("2026-10", 1e7, 20.0)       # the newest report
    assert (f.loc["TST", "name"], f.loc["TST", "founder_key"], f.loc["TST", "on_tefas"]) == ("ÖRNEK HİSSE SENEDİ FONU", "ornek", 1)
    assert pd.isna(f.loc["SRB", "period"]) and f.loc["SRB", "r1y"] == 20.0 and f.loc["SRB", "on_tefas"] == 0         # returns only
    assert f.loc["NEW", "name"] == "TABLODA OLMAYAN FON" and pd.isna(f.loc["NEW", "r1y"]) and pd.isna(f.loc["NEW", "founder_key"])
    # a fund known only by its returns still gets its company, from the way its name opens
    assert funds.company_from_name("TERA PORTFÖY BİRİNCİ SERBEST FON") == "TERA PORTFÖY"
    assert funds.company_from_name("HSBC PYŞ MUTLAK GETİRİ FONU") == "HSBC PORTFÖY" and funds.company_from_name("ÖRNEK SERBEST FON") is None
    assert funds.founder_key(funds.company_from_name("İŞ PORTFÖY BIST 30 ENDEKSİ FONU")) == "is" == funds.founder_key("İŞ PORTFÖY YÖNETİMİ A.Ş.")
    assert pd.isna(f.loc["SRB", "founder"]) and pd.isna(f.loc["SRB", "founder_key"])
    peers = out["fund_peers"].set_index("umbrella")
    assert peers.loc["Hisse Senedi Şemsiye Fonu", "n"] == 2 and peers.loc["Hisse Senedi Şemsiye Fonu", "r1y"] == 9.0  # the median of 12 and 6
    assert len(out["fund_monthly"]) == 3 and list(out["fund_holdings"].columns) == funds.HOLDING_COLS
    months = out["fund_monthly"].set_index(["code", "period"])
    assert (months.loc[("TST", "2026-10"), "inflow"], f.loc["TST", "outflow"]) == (1.0, 2.0)
    assert pd.isna(months.loc[("TST", "2026-09"), "inflow"])  # zero in and zero out for the company's only fund: not filled in
    assert out["fund_holdings"].loc[0, "name"] == ""         # a missing name is stored as empty text
    # no text is longer than its column: one odd file must not stop the load
    assert len(out["fund_holdings"].loc[1, "name"]) == 120 and pd.isna(f.loc["NEW", "manager"]) and pd.isna(f.loc["TST", "manager"])
    for table, widths in funds.TEXT_WIDTHS.items():
        for col, width in widths.items():
            assert all(len(v) <= width for v in out[table][col] if isinstance(v, str)), (table, col)
    assert list(out["fund_assets"].columns) == ["code", "period", "class", "pct"]
    empty = funds.serving_frames({"reports": pd.DataFrame(), "holdings": pd.DataFrame(), "assets": pd.DataFrame(), "tefas": tef})
    assert len(empty["funds"]) == 3 and empty["fund_monthly"].empty and empty["fund_holdings"].empty
    assert empty["funds"]["report_status"].isna().all()      # no report loaded, no listing: nothing is claimed
    # a fund whose newest report is an older month keeps it, and says what became of the newest one
    older = funds.serving_frames({"reports": rep[rep["period"] == "2026-09"], "holdings": hold.iloc[0:0], "assets": assets.iloc[0:0], "tefas": tef,
                                  "status": {"period": "2026-10", "by_code": {}}})["funds"].set_index("code")
    assert (older.loc["TST", "period"], older.loc["TST", "report_status"]) == ("2026-09", "not_filed")


# --------------------------------------------------------------------------- more prints of the same layouts
def test_a_layout_is_told_by_its_labels_and_the_period_by_whatever_the_title_gives():
    plain = SECOND.replace("EKİM 2026 AYLIK PORTFÖY", "EKİM 2026 PORTFÖY")            # no "AYLIK" in the title
    assert funds.parse_report(plain)["period_end"] == "2026-10-31"
    english = SECOND.replace("TS2 FON EKİM 2026 AYLIK PORTFÖY DAĞILIM RAPORU", "OCTOBER 2026")      # the code then opens the fund's name
    assert (funds.parse_report(english)["code"], funds.parse_report(english)["period"]) == ("TS2", "2026-10")
    # a weekly report titled with its week number only: the week is the listing's to say
    numbered = SECOND.replace("EKİM 2026 AYLIK PORTFÖY", "43.HAFTALIK PORTFÖY")
    with pytest.raises(ValueError, match="no period in the title"):
        funds.parse_report(numbered, period="2026-10")       # a month from the listing is no answer for a weekly report
    w = funds.parse_report(numbered, week_end="2026-10-30")
    assert (w["period"], w["period_end"], w["period_kind"]) == ("2026-10", "2026-10-30", "week")
    # ... and one titled with a month only. Its prices are those of the listed week's Friday or of the month's end:
    # the later of the two that had passed when it was filed (checked against the market's closes)
    for text in (SECOND.replace("AYLIK PORTFÖY", "HAFTALIK PORTFÖY"), SECOND, CUSTODIAN):
        early = funds.parse_report(text, week_end="2026-10-23", published="2026-10-27")       # October is not over: the Friday
        assert (early["period_end"], early["period_kind"]) == ("2026-10-23", "week")
        closing = funds.parse_report(text, week_end="2026-10-23", published="2026-11-03")     # filed after the month end: the month end
        assert (closing["period"], closing["period_end"], closing["period_kind"]) == ("2026-10", "2026-10-31", "month")
        late = funds.parse_report(text, week_end="2026-11-06", published="2026-11-10")        # a later week under the old title: the Friday
        assert (late["period"], late["period_end"], late["period_kind"]) == ("2026-11", "2026-11-06", "week")
    # a file that prints its dates is taken at its word
    assert funds.parse_report(CUSTODIAN.replace("Ekim-2026", "19/10/2026 - 23/10/2026"), week_end="2026-10-30")["period_end"] == "2026-10-23"
    # a week printed through its weekend closes on the Friday, and belongs to that Friday's month
    ranged = SECOND.replace("TS2 FON EKİM 2026 AYLIK PORTFÖY DAĞILIM RAPORU", "26/10/2026 - 01/11/2026 HAFTALIK RAPOR")
    r = funds.parse_report(ranged)
    assert (r["code"], r["period"], r["period_end"], r["period_kind"]) == ("TS2", "2026-10", "2026-10-30", "week")
    # the custodian's period line with a space or a dot, and a title that wraps onto a second line
    for line in ("Ekim 2026", "Ekim.2026", "EKİM 2026"):
        assert funds.parse_report(CUSTODIAN.replace("Ekim-2026", line))["period_end"] == "2026-10-31"
    wrapped = CUSTODIAN.replace("FONU (HİSSE SENEDİ YOĞUN FON)\nEkim-2026\nI-FONU", "FONU (HİSSE SENEDİ\nYOĞUN FON)\nEkim-2026\nI-FONU", 1)
    assert wrapped != CUSTODIAN and funds.parse_report(wrapped)["code"] == "TST"
    # no code anywhere in print: the listing's is taken; a code in print that is not the listing's is reported as it stands
    bare = CUSTODIAN.replace("TST-ÖRNEK", "ÖRNEK")
    assert funds.parse_report(bare, code="XY1")["code"] == "XY1" and funds.parse_report(CUSTODIAN, code="XY1")["code"] == "TST"
    with pytest.raises(ValueError, match="no fund code"):
        funds.parse_report(bare)


def test_second_layout_in_turkish_numbers_with_foreign_shares_and_small_lots():
    tr = SECOND
    for en, t in (("150,000,000.00", "150.000.000,00"), ("20,000,000.00", "20.000.000,00"), ("400,000.00", "400.000,00"), ("50.000000", "50,000000"),
                  ("54.000000", "54,000000"), ("-7.41%", "-7,41%"), ("4.01%", "4,01%"), ("5.38%", "5,38%"), ("87.87%", "87,87%"), ("4.00%", "4,00%"),
                  ("2.42%", "2,42%"), ("1,500,000.25", "1.500.000,25"), ("700,000.00", "700.000,00"), ("20,100,000.00", "20.100.000,00"),
                  ("0 AAAAA 0.00 0 100,000.00 19.55 12.10.2026 0.00 0.00 1 5.43 1,543,000.00 8.30% 7.70% 7.72",
                   "0 AAAAA 0,00 0 100.000,00 19,5512.10.2026 0,00 0,00 1 5,43 1.543.000,00 8,30% 7,70% 7,72"),          # the price run into its date
                  ("0 BBBBB 0.00 0 150,000.00 66.83 21.10.2026 0.00 0.00 6 0.90 9,135,000.00 49.20% 45.60% 45.68",
                   "0 BBBBB 0,00 0 150.000,00 66,83 21.10.2026 0,00 0,00 6 0,90 9.135.000,00 49,20% 45,60% 45,68"),
                  ("TOPLAM 250,000.00 10,678,000.00", "GRUP TOPLAMI 250.000,00 10.678.000,00 57,50% 53,40")):
        assert en in tr
        tr = tr.replace(en, t)
    p, q = funds.parse_report(tr), funds.parse_report(SECOND)
    for key in ("nav", "units", "price", "prev_price", "r_period", "r_ytd", "r_1y", "inflow", "outflow", "portfolio_value", "assets", "holdings"):
        assert p[key] == q[key], key
    assert funds.tr_number("5.232.518.030") == 5_232_518_030.0 and funds.tr_number("-%10,02") == -10.02 and funds.tr_number("12.10.2026") is None
    # a foreign share: the code column holds its ISIN, the issuer column its ticker with the exchange
    foreign = SECOND.replace("TOPLAM 250,000.00 10,678,000.00",
                             "USD GOOGL US EQUITY 0 US02079K3059 0.00 0 300.00 261.46 23.10.2026 0.00 0.00 281.43 4,000,000.00 21.60% 20.00% 19.90\n"
                             "EUR TKMS GY EQUITY 0 DE000TKMS001 0.00 0 100.00 61.40 23.10.2026 0.00 0.00 81.43 1,000,000.00 5.40% 5.00% 4.97\n"
                             "TOPLAM 250,400.00 15,678,000.00")
    held = {(h["kind"], h["symbol"]): h for h in funds.parse_report(foreign)["holdings"]}
    assert set(held) == {("tr", "AAAAA"), ("tr", "BBBBB"), ("foreign", "GOOGL"), ("foreign", "TKMS GY")}           # another exchange keeps its code
    assert (held[("foreign", "GOOGL")]["isin"], held[("foreign", "GOOGL")]["value"], held[("foreign", "GOOGL")]["pct_total"]) == ("US02079K3059", 4_000_000.0, 19.9)
    # a lot too small for its percentages to be printed: its share of the fund is worked out
    small = SECOND.replace("TOPLAM 250,000.00 10,678,000.00", "TRY ÜÇÜNCÜ A.Ş CCC 1.24 45.502355 05.12.25 70.000000 200.00 0.01%\nTOPLAM 250,001.24 10,678,200.00")
    c = {h["symbol"]: h for h in funds.parse_report(small)["holdings"]}["CCC"]
    assert (c["nominal"], c["value"], c["pct_total"]) == (1.24, 200.0, 0.001)
    # the short table one print uses instead: ticker, issuer, nominal, value, share of the fund
    compact = SECOND
    for old, new in (("TRYBİRİNCİ SANAYİ 0 AAAAA 0.00 0 100,000.00 19.55 12.10.2026 0.00 0.00 1 5.43 1,543,000.00 8.30% 7.70% 7.72", "AAAAA BİRİNCİ SANAYİ 100,000.00 1,543,000.00 7.72%"),
                     ("TRY İKİNCİ GYO A.Ş. 0 BBBBB 0.00 0 150,000.00 66.83 21.10.2026 0.00 0.00 6 0.90 9,135,000.00 49.20% 45.60% 45.68", "BBBBB İKİNCİ GYO A.Ş. 150,000.00 9,135,000.00 45.68%"),
                     ("TOPLAM 250,000.00 10,678,000.00", "TOPLAM: 250,000.00 10,678,000.00")):
        assert old in compact
        compact = compact.replace(old, new)
    assert {h["symbol"]: (h["nominal"], h["value"], h["pct_total"]) for h in funds.parse_report(compact)["holdings"]} == {
        "AAAAA": (100_000.0, 1_543_000.0, 7.72), "BBBBB": (150_000.0, 9_135_000.0, 45.68)}


def test_share_lines_must_add_up_to_the_total_the_report_prints():
    # a line lost to garbled print: the rest no longer adds up to the group's total and the report is unread, not short of a share
    for text, pattern in ((CUSTODIAN.replace("TREBBBBB0027 400.000,00 5,250000", "TREBBBBB0027 400.000,,00 55,,250000"), "add up to 2,900,000.00, the report's total for them is 4,900,000.00"),
                          (SECOND.replace("0 BBBBB 0.00 0 150,000.00", "0 BBBBB 0.00 0 115500,,000000..0000"), "add up to 1,543,000.00")):
        with pytest.raises(ValueError, match=pattern):
            funds.parse_report(text)
    third = THIRD.replace("B.TERS REPO", "Ana Grup Toplamı 387,656.00 23,596,953.60100.00% 1.31%\nB.TERS REPO")
    assert len(funds.parse_report(third, code="GBH")["holdings"]) == 2
    with pytest.raises(ValueError, match="add up to 8,371,953.60"):
        funds.parse_report(third.replace("250,000.00 73.47 04.05.2026", "250,000.0073.4704.05.2026"), code="GBH")
    # a fund that reports no value at all is read as empty; a fund whose value cannot be found is not
    empty = funds.parse_report(CUSTODIAN.replace("Varlık Değeri : 10.000.000,00", "Varlık Değeri : 0.00"))
    assert empty["nav"] == 0.0 and len(empty["holdings"]) == 4
    with pytest.raises(ValueError, match="net asset value"):
        funds.parse_report(CUSTODIAN.replace("Varlık Değeri : 10.000.000,00", "Varlık Değeri :"))


def test_custodian_lines_that_do_not_come_out_whole():
    def held(text, **kw):
        return {(h["kind"], h["symbol"]): h for h in funds.parse_report(text, **kw)["holdings"]}

    base = held(CUSTODIAN)
    # columns printed without a gap: the price and its date, the nominal and the price, the unit value and the total
    glued = (CUSTODIAN.replace("10.000,00 95,500000 05/10/26", "10.000,00 95,50000005/10/26").replace("400.000,00 5,250000 02/10/26", "400.000,005,250000 02/10/26")
             .replace("40,000000 2.000.000,00 40,00 20,00 20,00", "40,0000002.000.000,00 40,00 20,00 20,00"))
    assert glued != CUSTODIAN and held(glued) == base
    # ... and a total glued to the percentage after it: the group's total line is still its total
    stuck = CUSTODIAN.replace("GRUP TOPLAMI 459.000,00 4.900.000,00 98,00", "GRUP TOPLAMI 459.000,00 4.900.000,0098,00")
    assert stuck != CUSTODIAN and held(stuck) == base
    with pytest.raises(ValueError, match="add up to"):
        funds.parse_report(stuck.replace("4.900.000,0098,00", "4.700.000,0098,00"))
    # a lot pledged as collateral: marked in front, and the line runs out of room for its last percentage
    pledged = CUSTODIAN.replace("CCC TL ÜÇÜNCÜ 50.000,00 41,000000 20/10/26 80100511 40,000000 2.000.000,00 40,00 20,00 20,00",
                                "Tem.Ver. CCC TL ÜÇÜNCÜ 50.000,00 41,000000 20/10/26 80100511 40,000000 2.000.000,00 40,00 20,00")
    assert (held(pledged)[("tr", "CCC")]["value"], held(pledged)[("tr", "CCC")]["pct_total"]) == (2_000_000.0, 20.0)       # 2 mn of a fund worth 10 mn
    # the symbol printed above its numbers, the name letter by letter between them
    above = CUSTODIAN.replace("BBBBB TL İKİNCİ GYO TREBBBBB0027 400.000,00", "BBBBB TL İ\nK\nİ\nN\nTREBBBBB0027 400.000,00")
    b = held(above)[("tr", "BBBBB")]
    assert (b["value"], b["isin"], b["name"]) == (2_000_000.0, "TREBBBBB0027", "")
    # only the currency slipped a line up; and a foreign symbol with its exchange above a line that opens with the currency
    assert held(CUSTODIAN.replace("CCC TL ÜÇÜNCÜ 50.000,00", "TL HOLDİNG\nCCC ÜÇÜNCÜ 50.000,00"))[("tr", "CCC")]["value"] == 2_000_000.0
    up = CUSTODIAN.replace("XYZ US EQUITY USD EXAMPLE US0000000013 100,00", "XYZ FP EXAMPLE HOLDING SA-\nEUR FR0000000013 100,00")
    assert held(up)[("foreign", "XYZ FP")]["isin"] == "FR0000000013"
    # a ticker that is also a currency code: the currency is the one that follows it
    assert ("foreign", "NOK") in held(CUSTODIAN.replace("XYZ US EQUITY USD EXAMPLE", "NOK US USD EXAMPLE"))
    # numbers that cannot be given a symbol: the report is unread; a line worth nothing is no loss
    with pytest.raises(ValueError, match="1 share lines could not be matched"):
        funds.parse_report(CUSTODIAN.replace("CCC TL ÜÇÜNCÜ 50.000,00", "50.000,00"))
    lapsed = CUSTODIAN.replace("GRUP TOPLAMI 100,00 60.000,00", "EUR LAPSED RIGHT FR0000000021 5,00 0,000000 07/11/25 0,000000 0,00 0,00 0,00 0,00\nGRUP TOPLAMI 105,00 60.000,00")
    assert held(lapsed) == base
    # what is listed with the shares but is not one (a gold certificate) is counted towards the total and left out
    gold = CUSTODIAN.replace("GRUP TOPLAMI 459.000,00 4.900.000,00", "ALTIN.S1 TL HAZINE TRXDRP012213 100,00 70,000000 21/10/26 80100481 68,000000 6.800,00 0,10 0,07 0,07\nGRUP TOPLAMI 459.100,00 4.906.800,00")
    assert held(gold) == base and funds.parse_report(gold)["share_rows"] == 6
    # shares sold short and shares borrowed are sections of their own: not holdings
    short = CUSTODIAN.replace("DİĞER\nY.Fonu Türk", "AÇIĞA SATIŞ\nHisse Türk\nBBBBB TL İKİNCİ -71.586,00 30/10/26 5,000000 -357.930,00 -2,25 -1,58 -1,41\n"
                              "GRUP TOPLAMI -71.586,00 -357.930,00 -2,25 -1,58 -1,41\nÖDÜNÇ ALMA\nHisse Türk\nBBBBB TL İKİNCİ 71.586,00 30/10/26 190 5,000000 357.930,00 0,25 0,18 0,16\n"
                              "GRUP TOPLAMI 71.586,00 357.930,00 0,25 0,18 0,16\nDİĞER\nY.Fonu Türk")
    assert short != CUSTODIAN and held(short) == base
    # one print sets the labels of the first block on their own lines and each value after the next label
    shifted = CUSTODIAN.replace("""A-)Fonun Adı : TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE
SENEDİ YOĞUN FON)
B-)Kurucunun Ünvanı :
ÖRNEK PORTFÖY YÖNETİMİ A.Ş.
C-)Yöneticinin Ünvanı : ÖRNEK PORTFÖY YÖNETİMİ A.Ş.
D-)Toplam Değer/Net Varlık Değeri : 10.000.000,00
E-) Katılma Payı Sayısı : 4.000.000,000
F-)Fonun Kuruluş Tarihi : 08 Nisan 2025
G-)Fonun Süresi : Süresizdir.""", """A-)Fonun Adı
: TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU
B-)Kurucunun Ünvanı (HİSSE SENEDİ YOĞUN FON)
:
ÖRNEK PORTFÖY YÖNETİMİ A.Ş.
C-)Yöneticinin Ünvanı
:
D-)Toplam Değer/Net Varlık Değeri ÖRNEK PORTFÖY YÖNETİMİ A.Ş.
:
E-) Katılma Payı Sayısı 10.000.000,00
:
F-)Fonun Kuruluş Tarihi 4.000.000,000
:
G-)Fonun Süresi 08 Nisan 2025
:
Süresizdir.""").replace("A-)Ay Sonu Pay Fiyatı (TL) : 2,500000", "A-)Ay Sonu PayFiyatı(TL) : 2,500000")
    p, q = funds.parse_report(shifted), funds.parse_report(CUSTODIAN)
    assert shifted != CUSTODIAN and {k: p[k] for k in ("name", "founder", "manager", "nav", "units", "inception", "price", "holdings")} == {
        k: q[k] for k in ("name", "founder", "manager", "nav", "units", "inception", "price", "holdings")}


def test_third_layout_variants():
    tr = THIRD.replace("26/10/2026-30/10/2026", "01/10/2026 ve 31/10/2026")
    for en, t in (("0.00% 0 100,000.00 67.70 01.10.2026 0.00% 0 0.00 60.90 6,090,000.00 0.42% 0.34%", "0,00% 0 100.000,00 67,70 01.10.2026 0,00% 0 0,00 60,90 6.090.000,00 0,42% 0,34%"),
                  ("0.00% 0 250,000.00 73.47 04.05.2026 0.00% 0 0.00 60.90 15,225,000.00 1.04% 0.84%", "0,00% 0 250.000,00 73,47 04.05.2026 0,00% 0 0,00 60,90 15.225.000,00 1,04% 0,84%"),
                  # a lot whose percentages round to nothing is printed without them
                  ("0.00% 0 37,656.00 93.93 10.08.2026 0.00% 0 0.00 60.60 2,281,953.60 0.16% 0.13%", "0,00% 0 37.656,00 93,93 10.08.2026 0,00% 0 0,00 60,60 2.281.953,60"),
                  ("B.TERS REPO", "Ana Grup Toplamı 387.656,00 23.596.953,60100,00% 1,31%\nB.TERS REPO"),
                  ("45.00% 0 100,000.00 100.00 30.10.2026 0.00% 0 0.00 100.00 100,000.00 100.00% 5.48%", "45,00% 0 100.000,00 100,00 30.10.2026 0,00% 0 0,00 100,00 100.000,00 100,00% 5,48%"),
                  ("100,000,000.00", "100.000.000,00"), ("1,806,663,548.83", "1.806.663.548,83"), ("529,052,500", "529.052.500"), ("3.414904", "3,414904"),
                  ("3.525894", "3,525894"), ("-3.15%", "-3,15%"), ("3.66%", "3,66%"), ("6.05%", "6,05%"), ("1.45%", "1,45%"), ("5.48%", "5,48%"),
                  ("80.40%", "80,40%"), ("5.29%", "5,29%"), ("318,737.36", "318.737,36"), ("23,782,805.74", "23.782.805,74")):
        assert en in tr, en
        tr = tr.replace(en, t)
    p, q = funds.parse_report(tr, code="GBH"), funds.parse_report(THIRD, code="GBH")
    assert (p["period"], p["period_end"], p["period_kind"]) == ("2026-10", "2026-10-31", "month")
    for key in ("nav", "units", "price", "prev_price", "r_period", "r_ytd", "r_1y", "inflow", "outflow", "assets"):
        assert p[key] == q[key], key
    held = {h["symbol"]: h for h in p["holdings"]}
    assert held["AAAAA"] == {h["symbol"]: h for h in q["holdings"]}["AAAAA"]
    assert held["BBBBB"]["value"] == 2_281_953.6 and held["BBBBB"]["pct_total"] == pytest.approx(2_281_953.6 / 1_806_663_548.83 * 100, abs=1e-4)
    # a line without percentages counts only inside the share section: the same line in a transaction list is not a holding
    outside = THIRD + "IV- DÖNEM İÇİ ALIMLAR\nCCC.E ÜÇÜNCÜ A.Ş. TRECCCCC0014 0.00% 0 1,000.00 10.00 12.10.2026 0.00% 0 0.00 10.00 10,000.00\n"
    assert {h["symbol"] for h in funds.parse_report(outside, code="GBH")["holdings"]} == {"AAAAA", "BBBBB"}


# One company's November 2026 print: every percent sign stands apart from its number (GOH, idx 1708427)
THIRD_SPACED = """YATIRIM FONLARI PORTFÖY DAĞILIM RAPORU
ÜÇÜNCÜ PORTFÖY BIST 100 DIŞI ŞİRKETLER HİSSE SENEDİ (TL) FONU (HİSSE SENEDİ YOĞUN FON) | Kasım 2026 | Rapor dönemi: 01/11/2026-30/11/2026
I- FONU TANITICI BİLGİLER
A. FONUN ADI: ÜÇÜNCÜ PORTFÖY BIST 100 DIŞI ŞİRKETLER HİSSE SENEDİ (TL) FONU
B. KURUCUNUN ÜNVANI: ÜÇÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
C. YÖNETİCİNİN ÜNVANI: ÜÇÜNCÜ PORTFÖY YÖNETİMİ A.Ş.
Ç. FON TUTARI: (TL) 7.000.000,00
D. TOPLAM DEĞER: (TL) 373.449.897,62
E. KATILMA PAYI SAYISI : 32.382.077,00
F. FONUN KURULUŞ TARİHİ: 31/05/2021
G. FONUN SÜRESİ: SÜRESİZ
II-FONUN PERFORMANS BİLGİLERİ
A.AY SONU KATILMA PAYI FİYATI: 11,532611
B. ÖNCEKİ AY KATILMA PAYI FİYATI: 11,960238
C.AYLIK KATILMA PAYI FİYATI ARTIŞ ORANI: -3,58 %
Ç.YILBAŞINA GÖRE FİYAT ARTIŞ ORANI: -13,69 %
D.YILLIK KATILMA PAYI FİYAT ARTIŞ ORANI: -11,04 %
E. AYLIK ORTALAMA PORTFÖYDEKİ
MENKUL KIYMETLER YÜZDESİ
TERS REPO 7,73 %
PAY 91,36 %
F. AYLIK ORTALAMA TEDAVÜL ORANI: 4,68 %
III-FON PORTFÖY DEĞERİ TABLOSU
Sermaye Piyasası Aracı İhraççı Kurum Vade ISIN Kodu Nom. Faiz Oran Faiz Ödeme Nominal Değer Birim A. Fyt Satın A. Tar. İç İskt. Oran Borsa Szlş No Repo Tmnt Tut Günlük B. Deg Toplam Değer Grup% Toplam%
A.PAY
AAGYO.E AĞAOĞLU AVRASYA GAYRİMENKUL YATIRIM ORTAKLIĞI A.Ş. TREAGVR00014 0,00 % 0,00 144.000,00 20,35 08.05.2026 0,00 % 0,00 0,00 6,99 1.006.560,00 0,29 % 0,27 %
AGESA.E AGESA HAYAT VE EMEKLİLİK A.Ş. TRECUHE00019 0,00 % 0,00 17.500,00 233,72 01.10.2026 0,00 % 0,00 0,00 200,30 3.505.250,00 1,02 % 0,93 %
AGESA.E AGESA HAYAT VE EMEKLİLİK A.Ş. TRECUHE00019 0,00 % 0,00 21.000,00 257,33 11.09.2026 0,00 % 0,00 0,00 200,30 4.206.300,00 1,23 % 1,12 %
Ana Grup Toplamı 182.500,00 8.718.110,00 100,00 % 2,32 %
B.BORÇLANMA ARAÇLARI
"""


def test_a_percent_sign_printed_apart_from_its_number_belongs_to_it():
    # the stray "%" shifted every column: the last percentage (0,27) was read as the value of 144,000 lots
    p = funds.parse_report(THIRD_SPACED, code="GOH", period="2026-11")
    assert (p["layout"], p["period"], p["nav"], p["r_period"], p["r_ytd"]) == ("third", "2026-11", 373_449_897.62, -3.58, -13.69)
    assert p["assets"] == {"TERS REPO": 7.73, "PAY": 91.36}
    held = {h["symbol"]: h for h in p["holdings"]}
    assert (held["AAGYO"]["nominal"], held["AAGYO"]["value"], held["AAGYO"]["pct_total"]) == (144_000.0, 1_006_560.0, 0.27)
    assert held["AAGYO"]["name"] == "AĞAOĞLU AVRASYA GAYRİMENKUL YATIRIM ORTAKLIĞI A.Ş."
    assert (held["AGESA"]["nominal"], held["AGESA"]["value"], held["AGESA"]["pct_total"]) == (38_500.0, 7_711_550.0, 2.05)
    assert all("%" not in h["name"] for h in p["holdings"])
    # the same report with its signs where the other prints put them reads the same
    glued = re.sub(r"(\d) %", r"\1%", THIRD_SPACED)
    assert funds.parse_report(glued, code="GOH", period="2026-11") == p
    # and the group total is held against the lines again (it went unread while the sign stood apart)
    with pytest.raises(ValueError, match="share lines read add up"):
        funds.parse_report(THIRD_SPACED.replace("8.718.110,00 100,00 %", "9.718.110,00 100,00 %"), code="GOH", period="2026-11")
    # a sign before its number ("-%10.02", "%1.31") is not touched
    assert fund_reports._percent_signs("A -%10,02 B %1,31 C 0,29 % D") == "A -%10,02 B %1,31 C 0,29% D"


FIFTH_WEEKLY = """ZZH- HS SND SRBST FO
26 Ekim - 01 Kasım 2026 HAFTALIK RAPORU
1 - FONU TANITICI BİLGİLER
A - FONUN ADI : ZZH-BEŞİNCİ PORTFÖY HİSSE SND SRBST TL FON HSYF
B - KURUCUNUN ÜNVANI : BEŞİNCİ PORTFÖY YÖNETİMİ A.Ş.
C - YÖNETİCİNİN ÜNVANI : BEŞİNCİ PORTFÖY YÖNETİMİ A.Ş.
D - FON TUTARI : 10.000.000.000,000
E - FON TOPLAM DEĞERİ : 80.000.000,000
F - TEDAVÜLDEKİ PAY SAYISI : 4.000.000,000
G - FONUN KURULUŞ TARİHİ : 27.01.2022
H - FONUN SÜRESİ : SÜRESİZ
2 - FONUN PERFORMANSINA İLİŞKİN BİLGİLER
A - HAFTANIN SONU PAY FİYATI : 20,000000
B - ÖNCEKİ HAFTANIN PAY FİYATI : 20,500000
C - HAFTALIK PAY FİYATI ARTIŞ ORANI : -2,439024
D - YIL BAŞINA GÖRE FİYAT ARTIŞ ORANI : -32,740256
E - YILLIK PAY FİYATI ARTIŞ ORANI : -30,014327
F - HAFTALIK ORTALAMA PORTFÖYDEKİ MENKUL KIYMETLER YÜZDESİ
İMKB'de İşlem Gören Hisse Senetleri : 97,177923
Ters Repo : 0,426304
G - HAFTALIK ORTALAMA TEDAVÜL ORANI : 0,049273
J - KATILMA PAYI İHRAÇLARINDAN KAYNAKLANAN NAKİT GİRİŞLERİ : 616,50
K - KATILMA PAYI İADELERİNDEN KAYNAKLANAN NAKİT ÇIKIŞLARI : 168.439,50
3 - FON PORTFÖY DEĞERİ TABLOSU
A - HİSSE SENETLERİ İhraçcı Nominal Rayiç Değer Oran (%) Birim Alış Fiyatı
1. Banka İştirak ve Hissedarları
2. Diğer Ortaklıklar
1 AAAAA.E BİRİNCİ SANAYİ 60.000,000 4.000.000,00 4,878049 73,450
2 BBBBB.E İKİNCİ GYO 35.000,000 8.000.000,00 9,756098 103,499
3 ZPLIB.F BEŞİNCİ PORTFÖY YÖNET 65.000,000 11.433.500,00 13,943293 201,965
3. Yabancı Hisse Senetleri
B - DEVLET TAHVİLİ ve HAZİNE BONOLARI İhraçcı Nominal Rayiç Değer Oran (%)
C - TERS REPO İhraçcı Nominal Rayiç Değer Oran (%)
02.11.2026 TRT230233T10 HAZİNE 460.946 460.945,96 0,536001 606,284
4 - TOPLAM DEĞERİ TABLOSU
A. FON PORTFÖY DEĞERİ 82.000.000,00 102,500000
"""


def test_fifth_layout_weekly_lines_and_monthly_ruled_table():
    from finsent import fund_reports

    w = funds.parse_report(FIFTH_WEEKLY)
    assert (w["code"], w["layout"], w["period"], w["period_end"], w["period_kind"]) == ("ZZH", "fifth", "2026-10", "2026-10-30", "week")
    assert (w["name"], w["founder"], w["inception"]) == ("BEŞİNCİ PORTFÖY HİSSE SND SRBST TL FON HSYF", "BEŞİNCİ PORTFÖY YÖNETİMİ A.Ş.", "27.01.2022")
    assert (w["nav"], w["units"], w["price"], w["prev_price"], w["r_period"], w["inflow"], w["outflow"], w["portfolio_value"]) == (
        8e7, 4e6, 20.0, 20.5, -2.439024, 616.5, 168_439.5, 8.2e7)
    assert w["assets"] == {"İMKB'de İşlem Gören Hisse Senetleri": 97.177923, "Ters Repo": 0.426304}
    # fund units listed with the shares ("ZPLIB.F") are not shares; the share of the fund is worked out from its value
    assert [(h["symbol"], h["nominal"], h["value"], h["pct_portfolio"], h["pct_total"]) for h in w["holdings"]] == [
        ("BBBBB", 35_000.0, 8e6, 9.7561, 10.0), ("AAAAA", 60_000.0, 4e6, 4.878, 5.0)]
    with pytest.raises(ValueError, match="share line 2 of this layout is missing"):        # the lines are numbered
        funds.parse_report(FIFTH_WEEKLY.replace("2 BBBBB.E İKİNCİ GYO 35.000,000", "2 BBBBB.E İKİNCİ GYO 35.000,0"))

    # the monthly print: a ruled table whose cells wrap. Its rows come from the rulings, one line per row
    class Page:
        def extract_tables(self):
            head = ["A.PAY", "Isin Kodu", "İhraçcı", "Vade", "Nominal\nDeğer", "Birim\nAlış\nFiyatı", "Günlük\nBirim\nDeğer", "Toplam\nDeğer /\nNet\nVarlık\nDeğeri", "Grup (%)", "Toplam\n(%)"]
            return [[head,
                     ["", "AAAAA.E", "BİRİNCİ\nSANAYİ A.Ş.", "", "200.000,0\n00", "66,350000", "60,90000\n0", "12.180.0\n00,00", "60,36", "15,23"],
                     ["", "BBBBB.E", "İKİNCİ GYO", None, "1.210.000\n,000", "20,024000", "6,611570", "8.000.00\n0,00", "39,64", "10,00"],
                     ["ARA GRUP\nTOPLAMI", "", "", "", "1.410.000\n,000", "", "", "20.180.0\n00,00", "100,00", "25,23"],
                     ["GRUP TOPLAMI", "", "", "", "1.410.000\n,000", "", "", "20.180.0\n00,00", "100,00", "25,23"],
                     [h if i else "G. DİĞER\nVARLIKLAR" for i, h in enumerate(head)],
                     ["G.8. Katılma Payı", "", "", "", "", "", "", "", "", ""],
                     ["", "ZPLIB.F", "BEŞİNCİ\nPORTFÖY", "", "291.000,0\n00", "165,31600\n0", "175,9000\n00", "51.186.9\n00,00", "100,00", "63,98"],
                     ["FON/ORTAKLIK\nPORTFÖY\nDEĞERİ", "", "", "", "", "", "", "81.366.9\n00,00", "", "101,71"]]]

    table = fund_reports._table_lines(Page())
    assert table[1] == "¦  | AAAAA.E | BİRİNCİ SANAYİ A.Ş. |  | 200.000,000 | 66,350000 | 60,900000 | 12.180.000,00 | 60,36 | 15,23 ¦"
    monthly = (FIFTH_WEEKLY.replace("26 Ekim - 01 Kasım 2026 HAFTALIK RAPORU", "Ekim-2026 AYLIK RAPORU").replace("HAFTANIN SONU", "AY SONU").replace("ÖNCEKİ HAFTANIN", "ÖNCEKİ AY")
               .replace("HAFTALIK", "AYLIK"))
    monthly = monthly[:monthly.index("A - HİSSE SENETLERİ")] + "A.PAY Isin Kodu İhraçcı Vade Nominal Birim Günlük Toplam Grup (%) Toplam\nAAAAA.E BİRİNCİ 200.000,0 66,350000 60,90000 12.180.0 60,36 15,23\n00 0 00,00\n"
    with pytest.raises(ValueError, match="need the fine reading"):       # read without its rulings every number is cut in two: nothing to rely on
        funds.parse_report(monthly)
    m = funds.parse_report(monthly + "\n".join(table))
    assert (m["period"], m["period_end"], m["period_kind"], m["price"], m["portfolio_value"]) == ("2026-10", "2026-10-31", "month", 20.0, 81_366_900.0)
    assert [(h["symbol"], h["name"], h["nominal"], h["value"], h["pct_total"]) for h in m["holdings"]] == [
        ("AAAAA", "BİRİNCİ SANAYİ A.Ş.", 200_000.0, 12_180_000.0, 15.23), ("BBBBB", "İKİNCİ GYO", 1_210_000.0, 8_000_000.0, 10.0)]
    assert m["holdings"][0]["pct_portfolio"] == pytest.approx(12_180_000 / 81_366_900 * 100, abs=1e-4)
    with pytest.raises(ValueError, match="add up to 12,180,000.00"):
        funds.parse_report(monthly + "\n".join(t for t in table if "BBBBB" not in t))


def test_weekly_filers_close_the_month_with_its_last_full_week(tmp_path):
    assert funds.closing_friday("2026-09") == date(2026, 9, 25) and funds.closing_friday("2026-10") == date(2026, 10, 30)
    assert funds.listing_window("2026-09") == (date(2026, 9, 26), date(2026, 10, 14))
    conn = funds.connect(settings(tmp_path))
    week = lambda idx, code, n, day: {**listing(idx, code, "ÖRNEK PORTFÖY HİSSE SENEDİ SERBEST FON", n, day), "ruleType": f"{n}. Hafta"}  # noqa: E731
    funds.record_listing(conn, [
        week(1, "SR1", 38, "29.09.2026 10:00:00"), week(2, "SR2", 38, "30.09.2026 10:00:00"), week(3, "SR3", 38, "01.10.2026 10:00:00"),
        week(4, "SR1", 39, "06.10.2026 10:00:00"), week(5, "SR2", 39, "06.10.2026 10:00:00"), week(6, "SR3", 39, "07.10.2026 10:00:00"),
        week(7, "SR4", 39, "07.10.2026 10:00:00"),           # the week that runs into October is October's first, however many file it
        {**listing(8, "HS1", "ÖRNEK PORTFÖY HİSSE SENEDİ FONU", 9, "05.10.2026 10:00:00"), "ruleType": "9. Ay"},
        {**listing(9, "SR9", "ÖRNEK PORTFÖY DOKUZUNCU SERBEST FON", 9, "03.03.2026 10:00:00"), "ruleType": "9. Hafta"}])     # week nine of the year
    assert sorted(funds.plan(conn, "2026-09")) == [(1, "SR1"), (2, "SR2"), (3, "SR3"), (8, "HS1")]
    assert conn.execute("SELECT kind FROM disclosure WHERE idx = 9").fetchone()[0] == "week" and funds.listed_period(conn, 9) is None
    assert funds.listed_period(conn, 8) == "2026-09" and funds.listed_week_end(conn, 8) is None
    # KAP counts weeks from the year's first Monday; a number that does not lead to the days before the publication gives way to them
    assert funds.listed_week_end(conn, 1) == "2026-09-25" and funds.listed_week_end(conn, 4) == "2026-10-02"
    conn.execute("UPDATE disclosure SET period_no = 12 WHERE idx = 4")
    assert funds.listed_week_end(conn, 4) == "2026-10-02"
    conn.close()


def test_listing_is_taken_a_day_at_a_time_and_each_day_once(tmp_path):
    class Lister:
        def __init__(self):
            self.asked = []

        def list_reports(self, start, end):
            self.asked.append(start)
            return [listing(100 + start.day, "HS1", "ÖRNEK PORTFÖY HİSSE SENEDİ FONU", 10, f"{start:%d.%m.%Y} 10:00:00")] if start.day == 2 else []

    conn, kap = funds.connect(settings(tmp_path)), Lister()
    assert funds.list_days(conn, kap, date(2026, 11, 1), date(2026, 11, 14), today=date(2026, 11, 3)) == 1
    assert kap.asked == [date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)]             # nothing past today
    funds.list_days(conn, kap, date(2026, 11, 1), date(2026, 11, 14), today=date(2026, 11, 4))
    assert kap.asked[3:] == [date(2026, 11, 3), date(2026, 11, 4)]                            # a day is final once it is over; the open one is asked again
    conn.close()


def test_the_report_among_a_disclosures_files_and_the_note_of_an_exempt_fund(tmp_path, monkeypatch):
    s = settings(tmp_path)
    texts = {b"pdf-annex": "IX-PORTFÖYE ALIŞLAR\n" + "05/10/26 AAAAA 1.000,00\n" * 20, b"pdf-report": CUSTODIAN, b"pdf-two": CUSTODIAN.replace("TST-", "TS3-")}
    monkeypatch.setattr(funds, "pdf_text", lambda pdf, fine=False: texts[pdf])
    monkeypatch.setattr(funds, "looks_like_report", lambda pdf: "FONU TANITICI" in funds.fold(texts[pdf]))

    class TwoFiles(FakeKap):
        def detail(self, idx):
            self.asked.append(idx)
            return [{"objId": f"{idx}a", "fileName": "A.pdf"}, {"objId": f"{idx}b", "fileName": "B.pdf"}][:self.count.get(idx, 2)], self.notes.get(idx, "")

        def download(self, obj_id):
            return self.files[obj_id]

    kap = TwoFiles({"1a": b"pdf-annex", "1b": b"pdf-report", "2a": b"pdf-annex", "3a": b"pdf-annex", "3b": b"pdf-two"},
                   notes={4: "paylarını sadece nitelikli yatırımcılara satan fonlar, portföy dağılım raporu hazırlama yükümlülüğünden muaftır."})
    kap.count = {2: 1, 4: 0, 5: 0}
    # the first file of disclosure 1 is the annex with the transactions: the one that opens like a report is kept
    out = funds.fetch_reports(s, [(1, "TST"), (4, "SR1"), (5, "SR2")], kap=kap)
    assert (out["stored"], out["failed"]) == (1, 2)
    conn = funds.connect(s)
    assert conn.execute("SELECT file_name FROM raw WHERE idx = 1").fetchone()[0] == "B.pdf"
    reasons = dict(conn.execute("SELECT idx, reason FROM failed"))
    assert "note: paylarını sadece" in reasons[4] and reasons[5].endswith("no PDF attachment")
    funds.record_listing(conn, [listing(4, "SR1", "ÖRNEK PORTFÖY BİRİNCİ SERBEST FON", 43, "04.11.2026 10:00:00"),
                                listing(5, "SR2", "ÖRNEK PORTFÖY İKİNCİ SERBEST FON", 43, "04.11.2026 10:00:00")])
    assert funds.report_status(conn, "2026-10") == {"SR1": "exempt", "SR2": "no_file"}
    # a store from before: the annex was kept for a report, and a disclosure without a file has no note. One more visit each.
    now = "2026-11-28T10:00:00"
    for idx, code, blob in ((2, "TS2", b"pdf-annex"), (3, "TS3", b"pdf-annex")):
        conn.execute("INSERT INTO disclosure (idx, code, title, year, period_no, published_at, listed_at, kind) VALUES (?,?,?,?,?,?,?,?)",
                     (idx, code, "ÖRNEK FON", 2026, 10, "2026-11-04T10:00:00", now, "month"))
        conn.execute("INSERT INTO raw (idx, file_name, pdf, fetched_at) VALUES (?,?,?,?)", (idx, "A.pdf", funds.zlib.compress(blob), now))
        conn.execute("INSERT INTO failed (idx, reason, at) VALUES (?,?,?)", (idx, f"{code}: ValueError('not a known report layout')", now))
    conn.execute("INSERT INTO failed (idx, reason, at) VALUES (6, 'SR3: no PDF attachment', ?)", (now,))
    conn.commit()
    conn.close()
    kap.asked, kap.count[6], kap.notes[6] = [], 0, "muaftır"
    assert funds.recheck(s, kap=kap) == {"asked": 4, "replaced": 1, "read": 1, "noted": 1}
    assert kap.asked == [2, 3, 5, 6]                         # not the read report, not the disclosure whose note is known
    conn = funds.connect(s)
    assert conn.execute("SELECT r.file_name, p.code FROM raw r JOIN report p ON p.idx = r.idx WHERE r.idx = 3").fetchone() == ("B.pdf", "TS3")
    reasons = dict(conn.execute("SELECT idx, reason FROM failed"))
    assert set(reasons) == {2, 4, 5, 6} and "note: muaftır" in reasons[6] and all(funds.RECHECKED in reasons[i] for i in (2, 5, 6))
    conn.close()
    kap.asked = []
    assert funds.recheck(s, kap=kap)["asked"] == 0 and kap.asked == []       # each disclosure is asked once


def test_a_file_the_plain_reading_garbles_is_read_fine(tmp_path, monkeypatch):
    s = settings(tmp_path)
    garbled = CUSTODIAN.replace("BBBBB TL İKİNCİ GYO TREBBBBB0027 400.000,00", "BBBBBTTLL İİKKİİNNCCİİ 400.000,00")
    calls = []

    def reader(pdf, fine=False):
        calls.append(fine)
        return CUSTODIAN if fine else garbled

    monkeypatch.setattr(funds, "pdf_text", reader)
    out = funds.fetch_reports(s, [(1, "TST")], kap=FakeKap({1: b"pdf"}))
    assert out["stored"] == 1 and calls == [False, True]
    with funds.connect(s, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM holding").fetchone()[0] == 4
    assert funds.reparse(s) == {"parsed": 1, "failed": 0} and calls == [False, True]      # both readings are kept: no PDF is opened again
    # a scan has no text to read finer
    monkeypatch.setattr(funds, "pdf_text", lambda pdf, fine=False: calls.append(fine) or "1")
    assert funds.fetch_reports(s, [(2, "SCN")], kap=FakeKap({2: b"scan"}))["failed"] == 1 and calls == [False, True, False]


# --------------------------------------------------------------------------- reports filed as pictures of pages
PICTURE = """ORNEK PORTFOY BIRINCI HISSE SENEDI FONU (HISSE SENEDI YOGUN FON)
(TS6)
01/10/2026-31/10/2026TARiHLERiARASIFON RAPORU
I-FONU TANITICI BILGILER
A-FONUN ADI ORNEKPORTFOYBIRINCIHISSESENEDIFONU(HISSESENEDIYOGUNFON)
B-KURUCUNUN UNVANI ORNEKPORTFOYYONETIMIA.S
C-YONETiCiNiN UNVANI ORNEKPORTFOYYONETIMIA.S
C-FON TUTARI 30,000,000
D-TOPLAMDEGER 50,000,000.00
E-KATILMAPAYISAYISI 2,000,000
F-FONUNKURULUSU TARIHI 26/11/1996
G-FONUN SURESI SURESIZ
II-FONUNPERFORMANSINAILISKINOZELBILGILER A-AYSONUKATILMAPAYFIYATI(30/10/2026) 25.000000
B-ONCEKIAYKATILMAPAYFIYATI(30/09/2026) 27.500000
C-AYLIKKATILMAPAYIFiYATIARTISORANI(30/09/2026-30/10/2026) -9.09%
C-YILBASINA GORE FiYAT ARTIS ORANI(31/12/2025-30/10/2026) -11.32%
D-YILLIKKATILMAPAYIFIYATIARTISORANI(31/10/2025-30/10/2026) -14.67%
E-AYLIKORT.PORTFOYDEKIMENK.KIY.YUZDESI
---Hisse Senedi 88.25%
--T.Repo 7.84%
F-AYLIKORTALAMATEDAVULORANI 3.73%
G-AYLIKORTALAMAPORTFOYDEViRHIZI
--Hisse Senedi 0.06%
H- KATILMA PAYI iHRACLARINDAN KAYNAKLANAN NAKiT GiRiSLERi 479,832.38
1-KATILMA PAYI iADELERiNDENKAYNAKLANAN NAKiT CIKISLARI 9,073,261.47
III-FONPORTFOYDEGERITABLOSU
Sermaye Nominal
Piyasasl lhraccl Isin Kodu Degeri Toplam Deger Grup(%) )Toplam(%)
A.Pay AAAAA BIRINCISANAYIVE TICARETA.S. TREAAAAA0011 1,000,000.000 12,000,000.00 30.00 24.00
BBBBBIKINCIGYOA.S. TREBBBBB0027 200,000.500 20,000,000.00 50.00 40.00
CCC UCUNCU HOLDING A.S. TRECCCCC0035 0.722 8.00 0.00 0.00
DDDD DORDUNCU ENERJI A.S. TREDDDDD0019 400,000.000 7,999,992.00 20.00 16.00
A.Grup Toplam 1,600,001.222 40,000,000.00 80.00 80.00
C.Turev Araclar
VIOP F_AAAAA1126 1,970.000 0.00 0.00 0.00
"""


def test_a_report_read_from_pictures_must_agree_with_itself():
    tickers = {"AAAAA", "BBBBB", "CCC", "DDDD", "DDD"}
    p = funds.parse_report(PICTURE, code="TS6", tickers=tickers)
    assert (p["code"], p["layout"], p["period"], p["period_end"], p["period_kind"]) == ("TS6", "picture", "2026-10", "2026-10-31", "month")
    assert (p["nav"], p["units"], p["price"], p["prev_price"], p["r_period"], p["r_ytd"], p["r_1y"]) == (5e7, 2e6, 25.0, 27.5, -9.09, -11.32, -14.67)
    assert (p["inflow"], p["outflow"], p["inception"], p["founder"]) == (479_832.38, 9_073_261.47, "26/11/1996", "ORNEK PORTFÖY YÖNETİMİ A.Ş.")
    assert p["assets"] == {"Hisse Senedi": 88.25, "T.Repo": 7.84} and p["name"].startswith("ORNEK PORTFOY BIRINCI")
    held = {h["symbol"]: h for h in p["holdings"]}
    # the ticker that ran into the issuer's name is cut off at the known ticker; the small lot's value is not taken for a percentage
    assert {k: (h["nominal"], h["value"], h["pct_total"]) for k, h in held.items()} == {
        "AAAAA": (1_000_000.0, 12_000_000.0, 24.0), "BBBBB": (200_000.5, 20_000_000.0, 40.0), "CCC": (0.722, 8.0, 0.0), "DDDD": (400_000.0, 7_999_992.0, 16.0)}
    assert held["BBBBB"]["isin"] == "TREBBBBB0027" and funds.parse_report(PICTURE, tickers=tickers)["code"] == "TS6"      # the code in the title's brackets
    # one digit misread in a value, or in a nominal: the lines no longer add up to the totals the picture shows
    with pytest.raises(ValueError, match=r"share lines read add up to 40,000,008.00"):
        funds.parse_report(PICTURE.replace("7,999,992.00", "7,999,999.00").replace("8.00 0.00 0.00", "9.00 0.00 0.00"), code="TS6", tickers=tickers)
    with pytest.raises(ValueError, match=r"share \(nominal\) lines read add up to 1,900,001.22, the report's total for them is 1,600,001.22"):
        funds.parse_report(PICTURE.replace("400,000.000 7,999,992.00", "700,000.000 7,999,992.00"), code="TS6", tickers=tickers)
    # a ticker nobody knows was misread; without a ticker list the print's own word is taken
    with pytest.raises(ValueError, match="no ticker in it"):
        funds.parse_report(PICTURE.replace("CCC UCUNCU", "CCO UCUNCU"), code="TS6", tickers=tickers)
    # ... unless other reports have shown which ticker the line's ISIN belongs to; the same helps a line whose ticker did not come out at all
    by_isin = {"TRECCCCC0035": "CCC", "TREDDDDD0019": "DDDD"}
    for text in (PICTURE.replace("CCC UCUNCU", "CCO UCUNCU"), PICTURE.replace("DDDD DORDUNCU ENERJI", "DORDUNCU ENERJI")):
        assert {h["symbol"] for h in funds.parse_report(text, code="TS6", tickers=tickers, isins=by_isin)["holdings"]} == {"AAAAA", "BBBBB", "CCC", "DDDD"}
    # numbers the reading cut at a separator are put back together; a digit read twice is not repaired and the sums refuse it
    cut = PICTURE.replace("1,000,000.000 12,000,000.00 30.00", "1,000,000. 000 12,000 ,000.00 30.00")
    assert cut != PICTURE and funds.parse_report(cut, code="TS6", tickers=tickers)["holdings"] == p["holdings"]
    with pytest.raises(ValueError, match="add up"):
        funds.parse_report(PICTURE.replace("1,000,000.000 12,000,000.00 30.00", "1,000,000.000 12,000, 0,000.00 30.00"), code="TS6", tickers=tickers)
    apart = PICTURE.replace("BBBBBIKINCIGYOA.S.", "BBBBB IKINCI GYO A.S.")
    assert "CCO" in {h["symbol"] for h in funds.parse_report(apart.replace("CCC UCUNCU", "CCO UCUNCU"), code="TS6")["holdings"]}
    with pytest.raises(ValueError, match="'BBBBBIKINCIGYOA.': no ticker in it"):          # ... but a ticker run into a name cannot be cut without one
        funds.parse_report(PICTURE, code="TS6")
    # the wide table prints the unit value: a line must also agree with itself
    wide = PICTURE.replace("TREAAAAA0011 1,000,000.000 12,000,000.00 30.00 24.00", "TREAAAAA0011 TL 0.0000 0 1,000,000.000 11.5000000 04/02/26 0.0000 0 0.00 12.000000 12,000,000.00 30.00 24.00")
    assert {h["symbol"]: h["value"] for h in funds.parse_report(wide, code="TS6", tickers=tickers)["holdings"]}["AAAAA"] == 12_000_000.0
    with pytest.raises(ValueError, match="does not agree with itself"):
        funds.parse_report(wide.replace("0.00 12.000000 12,000,000.00", "0.00 12.800000 12,000,000.00"), code="TS6", tickers=tickers)
    # the fund's value is its units times its unit price: a first block the reading ran together, or one digit of the three, and the report is unread
    for a, b in (("D-TOPLAMDEGER 50,000,000.00", "D-TOPLAMDEGER 2,000,000"), ("E-KATILMAPAYISAYISI 2,000,000", "E-KATILMAPAYISAYISI 2,800,000"),
                 ("A-AYSONUKATILMAPAYFIYATI(30/10/2026) 25.000000", "A-AYSONUKATILMAPAYFIYATI(30/10/2026) 26.000000")):
        assert a in PICTURE
        with pytest.raises(ValueError, match="units and unit price"):
            funds.parse_report(PICTURE.replace(a, b), code="TS6", tickers=tickers)


def test_rows_of_a_picture_table_are_told_by_its_rulings():
    import numpy as np

    from finsent import fund_ocr

    grey = np.full((400, 600), 255, dtype=np.uint8)
    grey[10:50] = 210                                        # a shaded title block
    for y in (100, 160, 250, 300):                           # thin rulings: three white rows between them
        grey[y:y + 2, 20:580] = 200
    grey[120:140, 30:60] = 0                                 # ink does not make a ruling
    rows = fund_ocr.bands(grey)
    # the shaded block, the gap under it, and the three white rows between the rulings
    assert rows == [(10, 50, True), (50, 100, False), (102, 160, False), (162, 250, False), (252, 300, False)]
    boxes = [(300, 20, 500, 40, "BASLIK"),                   # outside the rulings: a line of its own
             (30, 120, 80, 140, "AAAAA"), (100, 108, 250, 124, "BIRINCI SANAYI"), (100, 128, 250, 144, "VE TICARET A.S."), (400, 120, 500, 140, "1,000.00"),
             (30, 195, 80, 215, "BBBBB"), (100, 195, 250, 215, "IKINCI GYO"), (400, 195, 500, 215, "2,000.00"),
             (30, 330, 200, 350, "A.Grup Toplam"), (400, 331, 500, 351, "3,000.00")]
    # a name wrapped onto two lines stays in its row, with the ticker that stands between the two
    assert fund_ocr.lines_of(boxes, rows) == ["BASLIK", "AAAAA BIRINCI SANAYI VE TICARET A.S. 1,000.00", "BBBBB IKINCI GYO 2,000.00", "A.Grup Toplam 3,000.00"]


def test_picture_files_are_read_in_a_batch_of_their_own(tmp_path, monkeypatch):
    from finsent import fund_ocr

    s = replace(settings(tmp_path), takas_db_path=str(tmp_path / "takas.db"))
    monkeypatch.setattr(funds, "pdf_text", lambda pdf, fine=False: "" if pdf == b"pictures" else CUSTODIAN)
    out = funds.fetch_reports(s, [(1, "TS6"), (2, "TST")], kap=FakeKap({1: b"pictures", 2: b"text"}))
    assert (out["stored"], out["failed"]) == (1, 1)          # a download never waits for OCR: the picture file is unread for now
    monkeypatch.setattr(fund_ocr, "available", lambda: False)
    assert "skipped" in funds.ocr_scans(s, workers=1)        # no OCR library: nothing happens
    monkeypatch.setattr(fund_ocr, "available", lambda: True)

    class Pool:                                              # the batch runs its workers in other processes; here, in this one
        def __init__(self, max_workers):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def map(self, fn, jobs):
            return (fn(j) for j in jobs)

    import concurrent.futures
    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", Pool)
    monkeypatch.setattr(fund_ocr, "ocr_text", lambda pdf: PICTURE)
    assert funds.ocr_scans(s, workers=1)["read"] == 1 and funds.ocr_scans(s, workers=1)["read"] == 0      # each file once
    # a picture report is held to the tickers the custody store knows: the one that ran into its issuer's name is cut off there
    assert funds.reparse(s, only_unread=True) == {"parsed": 0, "failed": 1}                  # no ticker list yet: "BBBBBIKINCIGYOA.S." is not a ticker
    from finsent import takas
    tc = takas.connect(s)
    for sym in ("AAAAA", "BBBBB", "CCC", "DDDD"):
        tc.execute("INSERT INTO snapshot VALUES (?,?,?,?,?,?,?)", (sym, "2026-10-30", 1.0, 1.0, 1.0, 1, "now"))
    tc.commit()
    assert funds.known_tickers(s) == {"AAAAA", "BBBBB", "CCC", "DDDD"} and funds.reparse(s, only_unread=True) == {"parsed": 1, "failed": 0}
    with funds.connect(s, readonly=True) as conn:
        assert conn.execute("SELECT code, period, nav FROM report WHERE idx = 1").fetchone() == ("TS6", "2026-10", 5e7)
        assert sorted(r[0] for r in conn.execute("SELECT symbol FROM holding WHERE code = 'TS6'")) == ["AAAAA", "BBBBB", "CCC", "DDDD"]
    tc.execute("DELETE FROM snapshot WHERE symbol = 'CCC'")                                # ... and a ticker it does not know was misread
    tc.commit()
    tc.close()
    assert funds.reparse(s) == {"parsed": 1, "failed": 1}
    with funds.connect(s, readonly=True) as conn:
        assert "no ticker in it" in conn.execute("SELECT reason FROM failed WHERE idx = 1").fetchone()[0]
    # the reading's settings changed: a picture file is read again on request (a text file never), and a reading that fails keeps the old text
    monkeypatch.setattr(fund_ocr, "ocr_text", lambda pdf: PICTURE.replace("(TS6)", "(TS6) again"))
    assert funds.ocr_scans(s, workers=1)["read"] == 0 and funds.ocr_scans(s, workers=1, again=[1, 2])["read"] == 1

    def ocr_body():
        with funds.connect(s, readonly=True) as conn:
            return funds.zlib.decompress(conn.execute("SELECT body FROM extracted_fine WHERE idx = 1").fetchone()[0]).decode()

    assert "(TS6) again" in ocr_body()

    def broken(pdf):
        raise RuntimeError("the engine stopped")

    monkeypatch.setattr(fund_ocr, "ocr_text", broken)
    assert (funds.ocr_scans(s, workers=1, again=[1])["failed"], ocr_body().count("(TS6) again")) == (1, 1)


def test_lots_are_restated_where_the_share_count_changed_since():
    # a report prints the price of its day; the market's closes are adjusted for every bonus issue and split since
    value = pd.Series([1900.0, 100.0, 52.0, 50.0, 10.0])
    nominal = pd.Series([100.0, 10.0, 5.0, 5.0, 0.0])
    close = pd.Series([1.0, 10.0, 10.0, float("nan"), 2.0])
    adj = funds.restated(value, nominal, close)
    assert list(adj[:3]) == [19.0, 1.0, 1.0]                 # 19 TL a share then, 1 TL now: one lot then is 19 lots now; 4 % off is no split
    assert pd.isna(adj[3]) and pd.isna(adj[4])               # no close, or no lots: unknown
    assert "adj" in funds.HOLDING_COLS and "adj DOUBLE NULL" in funds.SERVING_DDL[2]


def test_a_share_line_must_agree_with_itself():
    # lots times the day's unit value is the line's total: a misread lot count would pass the group total, which adds values
    wrong = CUSTODIAN.replace("BBBBB TL İKİNCİ GYO TREBBBBB0027 400.000,00 5,250000", "BBBBB TL İKİNCİ GYO TREBBBBB0027 40.000,00 5,250000")
    with pytest.raises(ValueError, match="does not agree with itself"):
        funds.parse_report(wrong)
    # the ruled layout prints an amount too wide for its column with its first digit in the cell to the left
    head = "¦ A.PAY | Isin Kodu | İhraçcı | Vade | Nominal Değer | Birim Alış Fiyatı | Günlük Birim Değer | Toplam Değer / Net Varlık Değeri | Grup (%) | Toplam (%) ¦"
    total = "¦ GRUP TOPLAMI |  |  |  | 11.613.349,500 |  |  | 49.821.269,36 | 100,00 | 62,28 ¦"
    monthly = (FIFTH_WEEKLY.replace("26 Ekim - 01 Kasım 2026 HAFTALIK RAPORU", "Ekim-2026 AYLIK RAPORU").replace("HAFTANIN SONU", "AY SONU").replace("ÖNCEKİ HAFTANIN", "ÖNCEKİ AY")
               .replace("HAFTALIK", "AYLIK"))
    monthly = monthly[:monthly.index("A - HİSSE SENETLERİ")]
    spilled = "¦  | AAAAA.E | BİRİNCİ SANAYİ | 1 | 1.613.349,500 | 9,514000 | 4,290000 | 49.821.269,36 | 100,00 | 62,28 ¦"
    p = funds.parse_report("\n".join([monthly, head, spilled, total]))
    assert [(h["symbol"], h["nominal"], h["value"]) for h in p["holdings"]] == [("AAAAA", 11_613_349.5, 49_821_269.36)]
    with pytest.raises(ValueError, match="AAAAA.E 1.613.349,500 x 4,290000 is not 49.821.269,36"):      # nothing to the left explains it: unread
        funds.parse_report("\n".join([monthly, head, spilled.replace("| 1 | 1.613", "|  | 1.613"), total]))


def test_a_weekly_filing_titled_with_a_month_is_dated_by_its_own_prices(tmp_path, monkeypatch):
    # its prices are the closes of the listed week's Friday or of the month's end, and neither the title nor the listing says which
    held = {"AAAAA": 100.0, "BBBBB": 5.0, "CCC": 40.0}                       # the unit values CUSTODIAN prints
    other = {"AAAAA": 104.0, "BBBBB": 5.3, "CCC": 38.5}

    def closes(**days):
        return funds.Closes(pd.DataFrame(list(days.values()), index=pd.to_datetime([d[1:].replace("_", "-") for d in days])))

    p = funds.parse_report(CUSTODIAN, week_end="2026-10-23", published="2026-11-03")
    assert (p["period_end"], p["candidates"]) == ("2026-10-31", ["2026-10-23", "2026-10-31"])      # the guess: the later of the two days
    assert p["window"] == ["2026-10-19", "2026-11-02"]                                             # from the week's Monday to the day before the filing
    on_friday = funds.settle_day(p, closes(d2026_10_22=other, d2026_10_23=held, d2026_10_30=other))
    assert (on_friday["period"], on_friday["period_end"], on_friday["period_kind"]) == ("2026-10", "2026-10-23", "week")
    at_month_end = funds.settle_day(p, closes(d2026_10_23=other, d2026_10_30=held))                # the 31st is a Saturday: the last session's closes
    assert (at_month_end["period_end"], at_month_end["period_kind"]) == ("2026-10-31", "month")
    # the other way round: a later week's filing under the old month's title, with the month-end prices
    late = funds.parse_report(CUSTODIAN, week_end="2026-11-06", published="2026-11-10")
    assert (late["period_end"], late["candidates"]) == ("2026-11-06", ["2026-11-06", "2026-10-31"])
    back = funds.settle_day(late, closes(d2026_10_30=held, d2026_11_06=other))
    assert (back["period"], back["period_end"], back["period_kind"]) == ("2026-10", "2026-10-31", "month")
    # a title that gives no usable month (garbled in print, another month's, a week number): the month end before the filing is a candidate too
    for text in (CUSTODIAN.replace("Ekim-2026", "E-2026"), CUSTODIAN.replace("Ekim-2026", "Kasım-2026"),
                 SECOND.replace("EKİM 2026 AYLIK PORTFÖY", "42.HAFTALIK PORTFÖY")):
        q = funds.parse_report(text, week_end="2026-10-23", published="2026-11-03")
        assert (q["period_end"], q["period_kind"], q["candidates"]) == ("2026-10-23", "week", ["2026-10-23", "2026-10-31"])
        assert funds.parse_report(text, week_end="2026-10-23", published="2026-10-27")["candidates"] == ["2026-10-23"]      # no month has ended since
    wrong_month = funds.parse_report(CUSTODIAN.replace("Ekim-2026", "Kasım-2026"), week_end="2026-10-23", published="2026-11-03")
    assert funds.settle_day(wrong_month, closes(d2026_10_23=other, d2026_10_30=held))["period_end"] == "2026-10-31"
    three = funds.parse_report(CUSTODIAN.replace("Ekim-2026", "Eylül-2026"), week_end="2026-10-23", published="2026-11-03")     # an old title: three days
    assert three["candidates"] == ["2026-10-23", "2026-09-30", "2026-10-31"] and three["period_end"] == "2026-10-23"
    assert funds.settle_day(three, closes(d2026_09_30=held, d2026_10_23=other, d2026_10_30=other))["period"] == "2026-09"
    # no clear answer, or no prices at all: the guess stands
    same = closes(d2026_10_23=held, d2026_10_30=held)
    assert funds.settle_day(p, same) is p and funds.settle_day(p, None) is p
    assert funds.settle_day(p, closes(d2026_10_23={**held, "CCC": 37.0, "BBBBB": 4.6}, d2026_10_30=other)) is p     # one line in three fits: not the Friday either
    # one or two priced lines: only when each carries the day's close and none carries the other day's
    two = closes(d2026_10_23={"AAAAA": 100.0, "BBBBB": 5.0}, d2026_10_30={"AAAAA": 104.0, "BBBBB": 5.3})
    assert funds.settle_day(p, two)["period_end"] == "2026-10-23"
    assert funds.settle_day(p, closes(d2026_10_23={"AAAAA": 100.0, "BBBBB": 5.0}, d2026_10_30={"AAAAA": 100.0, "BBBBB": 5.3})) is p      # one line fits both days
    assert funds.settle_day(p, closes(d2026_10_23={"AAAAA": 100.0, "BBBBB": 5.1}, d2026_10_30={"AAAAA": 104.0, "BBBBB": 5.3})) is p      # one line fits neither
    assert funds.settle_day(p, closes(d2026_10_23={"ZZZZZ": 1.0}, d2026_10_30={"ZZZZZ": 1.1})) is p                                      # no priced line at all
    assert funds.settle_day(funds.parse_report(CUSTODIAN, week_end="2026-10-23", published="2026-10-28"), closes(d2026_10_21={"AAAAA": 100.0}, d2026_10_23={"AAAAA": 99.0})
                            )["period_end"] == "2026-10-23"       # ... and never an odd day on so little
    # one likely day: the Friday, unless nearly every line carries the closes of another day of that week or of the days up to the filing
    one = funds.parse_report(CUSTODIAN, week_end="2026-10-23", published="2026-10-28")
    assert (one["candidates"], one["window"]) == (["2026-10-23"], ["2026-10-19", "2026-10-27"])
    quiet = {"AAAAA": 100.0, "BBBBB": 5.3, "CCC": 38.5}                                             # one stock closed where it had the day before
    assert funds.settle_day(one, closes(d2026_10_21=held, d2026_10_23=other, d2026_10_26=other)) | {"x": 1} == {
        **one, "period_end": "2026-10-21", "period_kind": "week", "x": 1}
    assert funds.settle_day(one, closes(d2026_10_21=held, d2026_10_22=held, d2026_10_23=other)) is one       # two days carry them: no telling
    assert funds.settle_day(one, closes(d2026_10_21={**held, "CCC": 39.0}, d2026_10_23=quiet)) is one          # two lines in three: not enough for an odd day
    assert funds.settle_day(one, closes(d2026_10_21=other, d2026_10_23=held, d2026_10_28=held)) is one       # the Friday's, as given (the 28th is outside the window)
    # a likely day keeps its place against an odd one that fits as well
    assert funds.settle_day(p, closes(d2026_10_21={**held, "CCC": 39.0}, d2026_10_23={**held, "CCC": 39.0}, d2026_10_30=other))["period_end"] == "2026-10-23"
    # a file that prints its dates, or one the listing has no week for, has nothing to settle
    assert "candidates" not in funds.parse_report(CUSTODIAN) and "candidates" not in funds.parse_report(CUSTODIAN.replace("Ekim-2026", "19/10/2026 - 23/10/2026"), week_end="2026-10-23")
    weekend = funds.parse_report(CUSTODIAN, week_end="2026-10-30", published="2026-11-03")
    assert (weekend["period_end"], weekend["period_kind"], weekend["candidates"]) == ("2026-10-31", "month", ["2026-10-30"])     # the 31st is a Saturday
    assert funds.settle_day(weekend, closes(d2026_10_29=other, d2026_10_30=held)) is weekend       # the same closes: the month the title names stands
    # the stored reports are read with the closes at hand
    s = settings(tmp_path)
    monkeypatch.setattr(funds, "pdf_text", lambda pdf, fine=False: CUSTODIAN)
    monkeypatch.setattr(funds, "market_closes", lambda settings: closes(d2026_10_22=other, d2026_10_23=held, d2026_10_30=other))
    with funds.connect(s) as conn:
        funds.record_listing(conn, [{"disclosureIndex": 7, "fundCode": "TST", "kapTitle": "ÖRNEK HİSSE SENEDİ FONU", "publishDate": "03.11.2026 10:00:00",
                                     "ruleType": "42. Hafta", "period": 42, "year": 2026, "attachmentCount": 1}])
        conn.commit()
    funds.fetch_reports(s, [(7, "TST")], kap=FakeKap({7: b"pdf"}))
    with funds.connect(s, readonly=True) as conn:
        assert conn.execute("SELECT period, period_end, period_kind FROM report").fetchall() == [("2026-10", "2026-10-23", "week")]


def test_a_months_report_is_of_its_listed_month_and_none_is_of_a_day_after_it_was_filed(tmp_path, monkeypatch):
    # a November 2026 report filed on 7 December 2026 printed "KASIM-2027"; its prices were the closes of 30 November 2026
    future = CUSTODIAN.replace("Ekim-2026", "Ekim-2027")
    assert funds.parse_report(future)["period"] == "2027-10"                                 # nothing to hold the print against: as printed
    with pytest.raises(ValueError, match="no period"):
        funds.parse_report(future, published="2026-11-05")                                   # a month still to come when it was filed is no month
    right = funds.parse_report(CUSTODIAN, period="2026-10", published="2026-11-05")
    assert funds.parse_report(future, period="2026-10", published="2026-11-05") == right       # a month's filing: the listing's month
    assert (right["period"], right["period_end"], right["period_kind"]) == ("2026-10", "2026-10-31", "month") and "candidates" not in right
    assert funds.parse_report(CUSTODIAN, published="2026-10-31")["period"] == "2026-10"     # filed on its last day: possible
    late = funds.parse_report(CUSTODIAN, period="2026-09", published="2026-10-31")
    assert (late["period"], late["candidates"]) == ("2026-10", ["2026-10-31", "2026-09-30"])    # ... and the print stands, the listing's month a candidate
    # another month that had passed, or other dates, in any layout: the print stands, the listing's month beside it for the prices to settle
    tickers = {"AAAAA", "BBBBB", "CCC", "DDDD"}
    for text, code in ((CUSTODIAN.replace("Ekim-2026", "Eylül-2026"), None), (CUSTODIAN.replace("Ekim-2026", "01/09/2026 - 30/09/2026"), None),
                       (THIRD.replace("26/10/2026-30/10/2026", "01/09/2026-30/09/2026"), "GBH"), (PICTURE.replace("01/10/2026-31/10/2026", "01/09/2026-30/09/2026"), "TS6")):
        q = funds.parse_report(text, code=code, period="2026-10", published="2026-11-05", tickers=tickers)
        assert (q["period"], q["period_end"], q["period_kind"], q["candidates"]) == ("2026-09", "2026-09-30", "month", ["2026-09-30", "2026-10-31"]), code
    # a day after the filing, in any layout: the listing's month, nothing to settle
    for text, code in ((CUSTODIAN.replace("Ekim-2026", "01/10/2027 - 31/10/2027"), None), (THIRD.replace("26/10/2026-30/10/2026", "01/10/2027-31/10/2027"), "GBH"),
                       (PICTURE.replace("01/10/2026-31/10/2026", "01/10/2027-31/10/2027"), "TS6")):
        q = funds.parse_report(text, code=code, period="2026-10", published="2026-11-05", tickers=tickers)
        assert (q["period"], q["period_end"], q["period_kind"]) == ("2026-10", "2026-10-31", "month") and "candidates" not in q, code
    # a weekly filing: a titled month still to come is no candidate, as before
    weekly = funds.parse_report(future, week_end="2026-10-23", published="2026-11-03")
    assert (weekly["period_end"], weekly["period_kind"], weekly["candidates"]) == ("2026-10-23", "week", ["2026-10-23", "2026-10-31"])

    # the report's own prices: the listed month's closes, or the printed month's (another month's report attached to this filing)
    held, other = {"AAAAA": 100.0, "BBBBB": 5.0, "CCC": 40.0}, {"AAAAA": 104.0, "BBBBB": 5.3, "CCC": 38.5}

    def closes(**days):
        return funds.Closes(pd.DataFrame(list(days.values()), index=pd.to_datetime([d[1:].replace("_", "-") for d in days])))

    september = CUSTODIAN.replace("Ekim-2026", "Eylül-2026")
    misprint = funds.parse_report(september, period="2026-10", published="2026-11-05")
    assert funds.settle_day(misprint, closes(d2026_09_30=other, d2026_10_30=held))["period"] == "2026-10"
    assert funds.settle_day(misprint, closes(d2026_09_30=held, d2026_10_30=other))["period"] == "2026-09"
    assert funds.settle_day(misprint, closes(d2026_09_30={"ZZZZZ": 1.0}, d2026_10_30={"ZZZZZ": 1.0})) == misprint      # no priced line: nothing settled
    # stored reports: a month's filing is that month's, or unread; no report is of a day after it was filed
    s = settings(tmp_path)
    texts = {b"misprint": future, b"forward": CUSTODIAN.replace("TST-", "TS1-").replace("Ekim-2026", "18/10/2027 - 22/10/2027"),
             b"september": september.replace("TST-", "TS3-"),
             b"listed": september.replace("TST-", "TS4-").replace("AAAAA", "HHHHH").replace("BBBBB", "IIIII").replace("CCC TL", "JJJ TL"),
             b"unpriced": september.replace("TST-", "TS5-").replace("AAAAA", "EEEEE").replace("BBBBB", "FFFFF").replace("CCC TL", "GGG TL")}
    monkeypatch.setattr(funds, "pdf_text", lambda pdf, fine=False: texts[pdf])
    # TS4's shares carry the closes of the listing's month, TS3's those of the printed one, TS5's none at all
    monkeypatch.setattr(funds, "market_closes", lambda settings: closes(d2026_09_30=held, d2026_10_30={**other, "HHHHH": 100.0, "IIIII": 5.0, "JJJ": 40.0}))
    with funds.connect(s) as conn:
        funds.record_listing(conn, [{**listing(1, "TST", "ÖRNEK HİSSE SENEDİ FONU", 10, "05.11.2026 10:00:00"), "ruleType": "10. Ay"},
                                    {**listing(2, "TS1", "ÖRNEK HİSSE SENEDİ SERBEST FON", 43, "05.11.2026 10:00:00"), "ruleType": "43. Hafta"},
                                    {**listing(3, "TS3", "ÖRNEK HİSSE SENEDİ FONU", 10, "05.11.2026 10:00:00"), "ruleType": "10. Ay"},
                                    {**listing(4, "TS4", "ÖRNEK HİSSE SENEDİ FONU", 10, "05.11.2026 10:00:00"), "ruleType": "10. Ay"},
                                    {**listing(5, "TS5", "ÖRNEK HİSSE SENEDİ FONU", 10, "05.11.2026 10:00:00"), "ruleType": "10. Ay"}])
    out = funds.fetch_reports(s, [(1, "TST"), (2, "TS1"), (3, "TS3"), (4, "TS4"), (5, "TS5")],
                              kap=FakeKap({1: b"misprint", 2: b"forward", 3: b"september", 4: b"listed", 5: b"unpriced"}))
    assert (out["stored"], out["failed"]) == (2, 3)
    with funds.connect(s, readonly=True) as conn:
        # the misprinted year: the listing's month; the print of another month whose prices are the listing month's closes: that month
        assert conn.execute("SELECT code, period, period_end FROM report ORDER BY code").fetchall() == [("TS4", "2026-10", "2026-10-31"), ("TST", "2026-10", "2026-10-31")]
        reasons = dict(conn.execute("SELECT idx, reason FROM failed"))
    assert "dated 2027-10-22, after it was filed on 2026-11-05" in reasons[2]
    # its prices are the printed day's: another month's report attached to this filing
    assert "prints 2026-09-30 and its prices do not say it is of 2026-10, the month the listing files it under" in reasons[3]
    # no priced line to tell: the print may be right and the listing wrong (one fund filed its November report under October), or the
    # other way round; neither month is taken on trust
    assert "prints 2026-09-30 and its prices do not say it is of 2026-10" in reasons[5]


def test_the_newest_month_is_the_latest_one_with_a_listing(tmp_path):
    # a weekly file with the prices of the next month's first days makes a report of that month: one fund's, not the market's newest month
    s = settings(tmp_path)
    with funds.connect(s) as conn:
        funds.record_listing(conn, [listing(1, "TST", "ÖRNEK HİSSE SENEDİ FONU", 10, "03.11.2026 10:00:00")])
        assert funds.newest_month(conn, {"2026-09", "2026-10", "2026-11"}) == "2026-10"
        assert funds.newest_month(conn, {"2026-08", "2026-09"}) == "2026-09" and funds.newest_month(conn, set()) is None      # no listing at all: the latest
    rep = pd.DataFrame([{"code": "TST", "period": "2026-10", "name": "A", "founder": None, "manager": None},
                        {"code": "ERK", "period": "2026-11", "name": "B", "founder": None, "manager": None}])
    f = funds.serving_frames({"reports": rep, "holdings": pd.DataFrame(), "assets": pd.DataFrame(), "tefas": pd.DataFrame(),
                              "status": {"period": "2026-10", "by_code": {}}})["funds"].set_index("code")
    assert list(f.loc[["TST", "ERK"], "report_status"]) == ["read", "read"]      # a report of a later day than the newest month is no missing report


def test_the_custodian_layout_read_from_pictures():
    # what the OCR step gives for this layout: no colon after a label, letters misread, a decimal comma read as a point, a lost minus
    def as_read(text):
        for a, b in ((" : ", " "), (" :", ""), (":", ""), ("Sayısı", "Sayisl"), ("Artış Oranı", "Artis Oranl"), ("o-)Yatırım Fonu 6,25", "0-)Yatirim Fonu 6.25"),
                     ("10.000.000,00", "10.000.000.00"), ("10.000,00 95,500000 05/10/26", "10.000.00 95.50000005/10/26"),
                     ("-1.000,00 95,500000 30/10/26", "1.000,00 95,500000 30/10/26"), ("III-FON PORTFÖY DEĞERİ TABLOSU", "II-FON PORTFOY DeGERi TABLOSU"),
                     ("a-)Hisse Senedi 88,50", "a-)Hisse Senedi 88.50"), ("Ekim-2026\nVADEYE", "Ekim-2026\nVADEYE")):
            text = text.replace(a, b)
        head = "TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE SENEDİ YOĞUN FON)\nEkim-2026\nVADEYE"
        return text.replace(head, head.replace("İ", "i"))        # the title repeated on the second page comes out in another case
    seen = as_read(CUSTODIAN)
    assert ":" not in seen and "10.000.00 95.50000005/10/26" in seen and "II-FON PORTFOY" in seen
    known = {"AAAAA", "BBBBB", "CCC"}
    p, text = funds.parse_report(seen, tickers=known), funds.parse_report(CUSTODIAN)
    assert [(h["kind"], h["symbol"], h["nominal"], h["value"]) for h in p["holdings"]] == [(h["kind"], h["symbol"], h["nominal"], h["value"]) for h in text["holdings"]]
    assert (p["code"], p["period_end"], p["nav"], p["units"], p["price"], p["prev_price"], p["r_period"]) == ("TST", "2026-10-31", 1e7, 4e6, 2.5, 2.75, -9.09)
    assert (p["inflow"], p["outflow"], p["r_ytd"], p["r_1y"]) == (150_000.0, 420_500.5, 12.5, 20.0)
    assert p["assets"] == {"Hisse Senedi": 88.5, "Yatırım Fonu": 6.25, "Repo-Trepo": 5.25}                 # in the template's own spelling
    assert (p["founder"], p["manager"]) == ("", "") and all(h["name"] == "" and h["isin"] == "" for h in p["holdings"])     # no names from a picture
    # a digit read from a picture can be wrong: what does not agree with itself stays unread
    for a, b, why in (("400.000,00 5,250000", "406.000,00 5,250000", "does not agree with itself"),
                      ("D-)Toplam Değer/Net Varlık Değeri 10.000.000.00", "D-)Toplam Değer/Net Varlık Değeri 10.800.000.00", "units and unit price"),
                      ("GRUP TOPLAMI 459.000,00 4.900.000,00", "GRUP TOPLAMI 459.000,00 4.900.800,00", "add up to"),
                      ("GRUP TOPLAMI 459.000,00 4.900.000,00", "GRUP TOPLAMI 459.100,00 4.900.000,00", "nominal"),
                      ("E-) Katılma Payı Sayisl 4.000.000,000", "E-) Katılma Payı Sayisl 4.000.000.000", "units and unit price")):
        assert a in seen, a
        with pytest.raises(ValueError, match=why):
            funds.parse_report(seen.replace(a, b), tickers=known)
    with pytest.raises(ValueError, match="no ticker in it"):
        funds.parse_report(seen, tickers={"AAAAA", "BBBBB"})
    # a share line the reading gave no ticker ("AL TIN" for a gold certificate's "ALTIN"): counted in the group's total, but no proof that the
    # line is a share at all, so the file stays unread (a text print lists fund units and certificates here, and they are left out)
    for a, b in (("BBBBB TL İKİNCİ GYO", "BB BBB TL İKİNCİ GYO"), ("BBBBB TL İKİNCİ GYO", "BBBBB.F TL İKİNCİ GYO")):
        assert a in seen
        with pytest.raises(ValueError, match="share line opens with 'BB.*': no ticker in it"):
            funds.parse_report(seen.replace(a, b), tickers=known)
        assert {h["symbol"] for h in funds.parse_report(CUSTODIAN.replace(a, b))["holdings"]} == {"AAAAA", "CCC", "XYZ"}      # a text print: left out
    # a lost minus on a line's share of the portfolio: the line's value has it ("-5.391.930,00 -4,85 4,01 -4,10" for "-4,85 -4,01 -4,10")
    lost = seen.replace("-100.000,00 -2,00 -1,00 -1,00", "-100.000,00 -2,00 1,00 -1,00")
    assert lost != seen
    aaaaa = next(h for h in funds.parse_report(lost, tickers=known)["holdings"] if h["symbol"] == "AAAAA")
    assert (aaaaa["nominal"], aaaaa["value"], aaaaa["pct_portfolio"], aaaaa["pct_total"]) == (9_000.0, 900_000.0, 9.0, 9.0)
    # a misread share of the portfolio or of the fund's value: the lines' shares no longer make up the group's total line
    for a, b, what in (("2.000.000,00 40,00 20,00 20,00\nTST", "2.000.000,00 40,00 26,00 20,00\nTST", "portfolio add up to 55.00%"),
                       ("2.000.000,00 40,00 20,00 20,00\nTST", "2.000.000,00 40,00 20,00 28,00\nTST", "fund's value add up to 57.00%")):
        assert a in seen, a
        with pytest.raises(ValueError, match=what):
            funds.parse_report(seen.replace(a, b), tickers=known)
    assert funds.parse_report(CUSTODIAN.replace("40,00 20,00 20,00\nTST", "40,00 26,00 28,00\nTST"))["holdings"]      # a text print: as printed
    # a period return the two unit prices do not give: one of the three was misread, none of the two unverified ones is kept
    odd = funds.parse_report(seen.replace("Artis Oranl (TL) -9,09", "Artis Oranl (TL) -9,89"), tickers=known)
    assert (odd["price"], odd["prev_price"], odd["r_period"]) == (2.5, None, None)
    # a text file never takes this road: its labels carry their colons
    assert funds.parse_report(CUSTODIAN)["founder"] == "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."
    # a print that draws no rulings inside the first block: the reading gives it as one line, its seven labels first, then their values
    block = seen[seen.index("A-)Fonun Adı"):seen.index("II-FONUN PERFORMANSINA")]
    one = ("A-)Fonun Adi B-)Kurucunun Unvani C-)Yoneticinin Unvanl D-)Toplam Deger/Net Varlik Degeri E-) Katilma Payi Sayisl F-)Fonun Kurulus Tarihi "
           "G-)Fonun Suresi TST-ÖRNEK PORTFÖY BİRİNCİ HİSSE SENEDİ FONU (HİSSE SENEDİ YOĞUN FON) ÖRNEK PORTFÖY YÖNETİMİ A.Ş. ÖRNEK PORTFÖY YÖNETİMİ A.Ş. "
           "10.000.000.00 4.000.000,000 08 Nisan 2025 Süresizdir.\n")
    merged = seen.replace(block, one)
    q = funds.parse_report(merged, tickers=known)
    assert merged != seen and (q["nav"], q["units"], q["price"], q["name"]) == (1e7, 4e6, 2.5, p["name"]) and q["holdings"] == p["holdings"]
    for a, b in (("4.000.000,000 08", "4.000.800,000 08"), ("10.000.000.00 4", "10.800.000.00 4"), ("10.000.000.00 4.000.000,000", "4.000.000,000 10.000.000.00")):
        with pytest.raises(ValueError, match="units and unit price"):          # the two figures are taken only as a pair that agrees with the price
            funds.parse_report(merged.replace(a, b), tickers=known)


def test_what_is_listed_with_the_shares_but_is_no_share_is_left_out():
    # units of an exchange-traded fund and a gold certificate stand in the share group of some reports: the ISIN tells them from shares
    hold = pd.DataFrame([
        {"code": "TST", "period": "2026-10", "kind": "tr", "symbol": "AAAAA", "isin": "TREAAAAA0011", "value": 9e5},
        {"code": "TST", "period": "2026-10", "kind": "tr", "symbol": "GLDXX", "isin": "TRYFNBK00055", "value": 3e5},      # a fund's units
        {"code": "TS2", "period": "2026-10", "kind": "tr", "symbol": "GLDXX", "isin": "", "value": 1e5},                  # another layout: no ISIN in print
        {"code": "TS2", "period": "2026-10", "kind": "tr", "symbol": "ALTIN", "isin": "TRXDRP012213", "value": 2e5},      # a certificate
        {"code": "TS2", "period": "2026-10", "kind": "tr", "symbol": "DOCOX", "isin": "AT0000818802", "value": 4e5},      # a foreign company listed in Istanbul: a share
        {"code": "TS2", "period": "2026-10", "kind": "tr", "symbol": "BBBBB", "isin": None, "value": 5e5},
        {"code": "TS2", "period": "2026-10", "kind": "foreign", "symbol": "GLDXX", "isin": "", "value": 7e5},             # a foreign share of the same name is another thing
    ])
    kept = funds.only_shares(hold)
    assert list(zip(kept["kind"], kept["symbol"])) == [("tr", "AAAAA"), ("tr", "DOCOX"), ("tr", "BBBBB"), ("foreign", "GLDXX")]
    assert funds.only_shares(hold.iloc[0:0]).empty and len(funds.only_shares(hold.drop(columns=["isin"]))) == 7


# --------------------------------------------------------------------------- prints the November 2026 reports brought (each one seen in stored files)
def test_a_stamp_over_the_first_heading_and_the_fifth_layout_with_the_templates_labels():
    # a company stamps "Kurum İçi Sınırsız Kullanım / Kişisel Veri Değil" at the height of the first heading: the two come out letter by letter
    stamped = CUSTODIAN.replace("I-FONU TANITICI BİLGİLER", "I-FONU TANITKICurI uBmİL İGçi İSLınEıRrsız Kullanım / Kişisel Veri Değil")
    assert stamped != CUSTODIAN and funds.parse_report(stamped) == funds.parse_report(CUSTODIAN)
    # another company prints the fifth layout with the first block's labels of the custodian's template and "KATILMA PAYI" in the prices' labels
    monthly = FIFTH_WEEKLY[:FIFTH_WEEKLY.index("A - HİSSE SENETLERİ")] + "4 - TOPLAM DEĞERİ TABLOSU\nTutar Oran (%)\nA. FON PORTFÖY DEĞERİ 82.000.000,00 102,500000\n"
    for old, new in (("26 Ekim - 01 Kasım 2026 HAFTALIK RAPORU", "Ekim - 2026 AYLIK RAPORU"), ("D - FON TUTARI : 10.000.000.000,000\n", ""),
                     ("E - FON TOPLAM DEĞERİ : 80.000.000,000", "D - TOPLAM DEĞER/NET VARLIK DEĞERİ : 80.000.000,00"),
                     ("F - TEDAVÜLDEKİ PAY SAYISI", "E - KATILMA PAYI SAYISI"), ("G - FONUN KURULUŞ TARİHİ", "F - FONUN KURULUŞ TARİHİ"),
                     ("H - FONUN SÜRESİ", "G - FONUN SÜRESİ"), ("A - HAFTANIN SONU PAY FİYATI", "A - AY SONU KATILMA PAYI FİYATI"),
                     ("B - ÖNCEKİ HAFTANIN PAY FİYATI", "B - ÖNCEKİ AY KATILMA PAYI FİYATI"), ("C - HAFTALIK PAY FİYATI", "C - AYLIK KATILMA PAYI FİYATI"),
                     ("E - YILLIK PAY FİYATI", "E - YILLIK KATILMA PAYI FİYATI"), ("F - HAFTALIK ORTALAMA", "F - AYLIK ORTALAMA"),
                     ("İMKB'de İşlem Gören Hisse Senetleri : 97,177923", "Vadeli Mevduat : 97,177923"), ("G - HAFTALIK ORTALAMA TEDAVÜL ORANI", "G - AYLIK ORTALAMA PORTFÖY DEVİR HIZI")):
        assert old in monthly, old
        monthly = monthly.replace(old, new)
    t = funds.parse_report(monthly)
    assert (t["code"], t["layout"], t["period"], t["period_end"], t["period_kind"], t["inception"]) == ("ZZH", "fifth", "2026-10", "2026-10-31", "month", "27.01.2022")
    assert (t["nav"], t["units"], t["price"], t["prev_price"], t["r_period"], t["r_1y"], t["portfolio_value"]) == (8e7, 4e6, 20.0, 20.5, -2.439024, -30.014327, 8.2e7)
    assert t["assets"] == {"Vadeli Mevduat": 97.177923, "Ters Repo": 0.426304} and t["holdings"] == []


def test_figures_a_print_sets_a_character_apart_are_put_back_together():
    from finsent import fund_reports

    # one print of the second layout lays blanks over its unit value and the head of the total after it: both come out a character at a time
    un = fund_reports._unspaced
    assert un("0.00 0.00 4 2 . 1 0 1 ,263,000.00 5.98%".split()) == ["0.00", "0.00", "42.10", "1,263,000.00", "5.98%"]
    assert un("4 1 . 2 5 2 3 ,512,500.00".split()) == ["41.25", "23,512,500.00"]
    assert un("2 1 0 . 5 0 1 0,520,000.00".split()) == ["210.50", "10,520,000.00"]       # "0,520,000.00" alone reads as 520,000.00
    assert un("# # # # # # # 1 1 ,250,000.00".split()) == ["#######", "11,250,000.00"]    # a unit value too wide for its column
    assert un("8 7 . 2 0 - 1 2,644,000.00".split()) == ["87.20", "-12,644,000.00"]
    for kept in ("1 . 4 5 362,500.00 1.22%", "0 . 0 0 0.00 0.00%", "1 5.43 1,543,000.00", "0 3 8 1 . 2 0 412,560,000.00"):
        assert un(kept.split()) == kept.split(), kept
    spaced = (SECOND.replace("0.00 0.00 1 5.43 1,543,000.00", "0.00 0.00 1 5 . 4 3 1 ,543,000.00")
              .replace("0.00 0.00 6 0.90 9,135,000.00", "0.00 0.00 6 0 . 9 0 9 ,135,000.00"))
    assert spaced != SECOND and funds.parse_report(spaced)["holdings"] == funds.parse_report(SECOND)["holdings"]
    # a nominal run into the purchase price before the date ("64.001,436.00"): a price does not open with a 0
    foreign = SECOND.replace("TOPLAM 250,000.00 10,678,000.00", "USD GOOGL US EQUITY 0 US02079K3059 0.00 0 300.00 261.46 23.10.2026 0.00 0.00 281.43 "
                             "4,000,000.00 21.60% 20.00% 19.90\nTOPLAM 250,300.00 14,678,000.00")
    glued = foreign.replace("300.00 261.46 23.10.2026", "300.00261.46 23.10.2026")
    assert glued != foreign and funds.parse_report(glued)["holdings"] == funds.parse_report(foreign)["holdings"]
    # a total glued to the percentages after it, more than one of them: each two-decimal one is cut off in turn
    assert fund_reports._unglue("4.900.000,0098,0049,00", ",") == ("4.900.000,00", "98,00", "49,00")
    assert fund_reports._unglue("289.232.210,37100,00", ",") == ("289.232.210,37", "100,00") and fund_reports._unglue("1.000,00", ",") == ("1.000,00",)
    stuck = CUSTODIAN.replace("GRUP TOPLAMI 459.000,00 4.900.000,00 98,00 49,00 49,00", "GRUP TOPLAMI 459.000,00 4.900.000,0098,0049,00 49,00")
    assert stuck != CUSTODIAN and funds.parse_report(stuck)["holdings"] == funds.parse_report(CUSTODIAN)["holdings"]


def test_separators_a_picture_reading_mixed_up_and_the_resolution_it_reads_at(monkeypatch):
    import io

    from PIL import Image

    from finsent import fund_ocr, fund_reports

    # the reading gives an English-format figure with a point for a comma ("2.203,300.00", "324.000.000"): amounts have two decimals, lots three
    tickers = {"AAAAA", "BBBBB", "CCC", "DDDD"}
    misread = PICTURE.replace("1,000,000.000 12,000,000.00", "1.000.000.000 12.000,000.00")
    assert misread != PICTURE and funds.parse_report(misread, code="TS6", tickers=tickers)["holdings"] == funds.parse_report(PICTURE, code="TS6", tickers=tickers)["holdings"]
    fix = fund_reports._picture_english
    assert (fix("2.203,300.00"), fix("324.000.000"), fix("-1.000,000.00")) == ("2,203,300.00", "324,000.000", "-1,000,000.00")
    for kept in ("324,000.000", "0.00", "1.36", "102.4457767", "12,000, 0,000.00", "TRAAAAAA91O5", "27/11/26"):
        assert fix(kept) == kept, kept
    # a page is read at 300 dpi whatever its picture's own resolution: at one and a half times a 144-dpi picture digits came out cut or doubled
    pdf = io.BytesIO()
    Image.new("RGB", (288, 144), "white").save(pdf, format="PDF", resolution=144)          # a page of 2 x 1 inches, its picture at 144 dpi
    shapes = []
    monkeypatch.setattr(fund_ocr, "engine", lambda: lambda image, use_cls: (shapes.append(image.shape) or [], None))
    assert fund_ocr.ocr_text(pdf.getvalue()) == "" and shapes == [(300, 600, 3)]


def test_symbols_printed_apart_from_their_numbers_in_the_custodians_layout():
    known = {"AAAAA", "BBBBB", "CCC"}

    def held(text, **kw):
        return {(h["kind"], h["symbol"]): (h["nominal"], h["value"]) for h in funds.parse_report(text, **kw)["holdings"]}

    base = held(CUSTODIAN)
    # the ticker on a line of its own between the currency and the issuer, the numbers below them opening with the lots
    row = "BBBBB TL İKİNCİ GYO TREBBBBB0027 400.000,00 5,250000 02/10/26 80100511 5,000000 2.000.000,00 40,00 20,00 20,00"
    apart = CUSTODIAN.replace(row, "TL İKİNCİ\nBBBBB\nGYO TREBBBBB0027\n400.000,00 5,250000 02/10/26 80100511 5,000000 2.000.000,00 40,00 20,00 20,00")
    assert apart != CUSTODIAN and held(apart, tickers=known) == base
    with pytest.raises(ValueError, match="1 share lines could not be matched"):
        funds.parse_report(apart)                                  # only a ticker the caller knows: a wrapped name leaves words like "GYO" alone
    with pytest.raises(ValueError, match="1 share lines could not be matched"):
        funds.parse_report(apart.replace("BBBBB\nGYO", "BBBBB\nCCC\nGYO"), tickers=known)          # two of them: which one is not clear
    # a foreign fund's cell under its numbers ("USD iShares 102,00 ..." / "IGV - İSHARES ..."), and one whose name runs past the first words
    foreign = "XYZ US EQUITY USD EXAMPLE US0000000013 100,00 10,000000 07/11/25 12,000000 60.000,00 100,00 0,60 0,60\nINC"
    cells = ("XYZ EUR 50,00 10,000000 07/11/25 12,000000 30.000,00 50,00 0,30 0,30\nXYZ EXAMPLE ENERGY AG DE0000000013\n"
             "USD iShares 50,00 10,000000 07/11/25 12,000000 30.000,00 50,00 0,30 0,30\nQQQ - İSHARES EXAMPLE TECH-\nUS0000000021\nSOFTWARE ETF")
    below = CUSTODIAN.replace(foreign, cells)
    assert below != CUSTODIAN
    p = {h["symbol"]: h for h in funds.parse_report(below)["holdings"] if h["kind"] == "foreign"}
    assert {k: (h["nominal"], h["value"], h["isin"]) for k, h in p.items()} == {"XYZ": (50.0, 30_000.0, "DE0000000013"), "QQQ": (50.0, 30_000.0, "US0000000021")}
    wide = below.replace("USD iShares 50,00", "QQQ - EXAMPLE FTSE EUROPE ETF USD EXAMPLE GROUP US0000000021 50,00").replace("QQQ - İSHARES EXAMPLE TECH-\nUS0000000021\n", "")
    assert {h["symbol"] for h in funds.parse_report(wide)["holdings"] if h["kind"] == "foreign"} == {"XYZ", "QQQ"}
    # without the cell the line has no symbol: the issuer line above it (it carries the ISIN) belongs to the row above, and is not taken
    with pytest.raises(ValueError, match="1 share lines could not be matched"):
        funds.parse_report(below.replace("QQQ - İSHARES EXAMPLE TECH-\n", ""))


def test_a_table_with_no_share_group_and_foreign_shares_of_the_fourth_layout():
    # a picture table that opens with another group: the asset list's "Hisse Senedi" is fund units, and the totals prove nothing was lost
    tickers = {"AAAAA", "BBBBB", "CCC", "DDDD"}
    groups = PICTURE[:PICTURE.index("A.Pay ")] + (
        "C.Kira Sertifikalari\nKIRA ORNEK VARLIK KIRALAMA A.S. 12/05/27 TRDORNK00011 TL 30.0000 0 20,000,000.000 1.0000000 05/06/26 0.0000 0 0.00 1.000000 20,000,000.00 100.00 40.00 40.00\n"
        "C.Grup Toplam 20,000,000.000 0.00 20,000,000.00 100.00 40.00 40.00\nG.Diger Varliklar\nBYF\n"
        "ORNEK PORTFOY YONETIMI A.S. --/--/-- TRYZZZZZ0012 TL 0.0000 0 20,000.000 1,200.0000000 08/05/26 0.0000 0 0.00 1,500.000000 30,000,000.00 100.00 60.00 60.00\n"
        "BYF Toplam 20,000.000 0.00 30,000,000.00 60.00 60.00 60.00\nG.Grup Toplam 20,000.000 0.00 30,000,000.00 100.00 60.00 60.00\n"
        "Fon Portfoy Degeri 0.00 50,000,000.00\nIV-FON TOPLAM DEGER TABLOSU\n")
    g = funds.parse_report(groups, code="TS6", tickers=tickers)
    assert (g["holdings"], g["share_table"], g["nav"], g["assets"]["Hisse Senedi"]) == ([], False, 5e7, 88.25)
    for a, b in (("Fon Portfoy Degeri 0.00 50,000,000.00", "Fon Portfoy Degeri 0.00 50,000,000.05"),          # the groups do not make up the portfolio
                 ("Fon Portfoy Degeri 0.00 50,000,000.00\n", ""),                                                  # nothing to prove it with
                 ("G.Diger Varliklar", "D.Grup Toplam 0.000 0.00 0.00 0.00 0.00 0.00\nG.Diger Varliklar")):      # foreign instruments: shares among them
        with pytest.raises(ValueError, match="no share line could be read"):
            funds.parse_report(groups.replace(a, b), code="TS6", tickers=tickers)
    # the fourth layout lists a foreign share by its own market's symbol: "MU", "V US", "AAPL.O", "MOGa.N"; each share group adds up to its total
    fourth = FOURTH.replace("B) YATIRIM FONU KATILMA PAYLARI :", "TOPLAM 540,000.00 5,562,200.00 13.25\nĞ) YABANCI HİSSE :\nSENETLERİ\n"
                            "MU US0000000013 EXAMPLE TECHNOLOGY INC 1,000.00 5,000,000.00 11.97\nV US US0000000021 Example Inc 100.00 1,000,000.00 2.39\n"
                            "AAPL.O US0000000039 EXAMPLE US 85.00 1,500,000.00 3.59\nMOGa.N US0000000047 Example Inc 55.00 900,000.00 2.15\n"
                            "TOPLAM 1,240.00 8,400,000.00 20.10\nB) YATIRIM FONU KATILMA PAYLARI :")
    f = funds.parse_report(fourth, code="YHI")
    assert {(h["kind"], h["symbol"]): h["value"] for h in f["holdings"]} == {
        ("tr", "AAAAA"): 2_118_000.0, ("tr", "BBBBB"): 2_095_200.0, ("tr", "CCC"): 1_349_000.0,
        ("foreign", "MU"): 5e6, ("foreign", "V"): 1e6, ("foreign", "AAPL.O"): 1.5e6, ("foreign", "MOGA.N"): 9e5}
    for line in ("V US US0000000021 Example Inc 100.00 1,000,000.00 2.39\n", "BBBBB TREBBBBB0017 İkinci GMYO 240,000.00 2,095,200.00 4.99\n"):
        with pytest.raises(ValueError, match="share lines read add up"):
            funds.parse_report(fourth.replace(line, ""), code="YHI")
    with pytest.raises(ValueError, match="share lines read add up"):        # a BIST group takes no foreign symbol
        funds.parse_report(fourth.replace("CCC TRECCCCC0014", "MU TRECCCCC0014"), code="YHI")


def test_a_picture_report_with_foreign_shares_is_read_only_where_its_table_shows_no_group_d():
    # foreign shares are listed in group D ("D.Yab.Ser.Piy.Araçları"), beside foreign bonds and funds and under no total of their own, and
    # this reading takes only group A apart: a report whose asset classes show foreign shares would lose them without a word
    tickers = {"AAAAA", "BBBBB", "CCC", "DDDD"}
    for cls in ("---Hisse Senedi.YABANCI 3.91%", "---HisseSenedi.YABANCl 3.91%"):       # as the reading gives it, a letter mixed up
        abroad = PICTURE.replace("--T.Repo 7.84%", f"--T.Repo 7.84%\n{cls}")
        with pytest.raises(ValueError, match=r"holds foreign shares \(Hisse ?Senedi.YABANC. 3.91%\), listed in its group D"):
            funds.parse_report(abroad, code="TS6", tickers=tickers)          # the reading stopped after group A: what group D holds is not in it
    assert funds.parse_report(PICTURE.replace("--T.Repo 7.84%", "--T.Repo 7.84%\n---Sgmk.YABANCI 3.91%"), code="TS6", tickers=tickers)["holdings"]
    # a table read to its end whose groups make up the portfolio's value, none of them group D: no foreign share was held at the period's end
    # (the class is the period's average; here foreign exchange-traded funds in group G)
    table = PICTURE[:PICTURE.index("A.Pay ")].replace("--T.Repo 7.84%", "--T.Repo 7.84%\n---Hisse Senedi.YABANCI 31.31%") + (
        "C.Kira Sertifikalari\nKIRA ORNEK VARLIK KIRALAMA A.S. 12/05/27 TRDORNK00011 TL 30.0000 0 20,000,000.000 1.0000000 05/06/26 0.0000 0 0.00 1.000000 20,000,000.00 100.00 40.00 40.00\n"
        "C.Grup Toplam 20,000,000.000 0.00 20,000,000.00 100.00 40.00 40.00\nG.Diger Varliklar\nYBYF\n"
        "SLV.US ISHARES --/--/-- US46428Q1094 USD 0.0000 0 15,000.000 79.9457756 29/06/26 0.0000 0 0.00 39.435000 30,000,000.00 100.00 60.00 60.00\n"
        "YBYF Toplam 15,000.000 0.00 30,000,000.00 60.00 60.00 60.00\nG.Grup Toplam 15,000.000 0.00 30,000,000.00 100.00 60.00 60.00\n"
        "Fon Portfoy Degeri 0.00 50,000,000.00\nIV-FON TOPLAM DEGER TABLOSU\n")
    t = funds.parse_report(table, code="TS6", tickers=tickers)
    assert (t["holdings"], t["share_table"], t["assets"]["Hisse Senedi.YABANCI"]) == ([], False, 31.31)
    for a, b in (("G.Diger Varliklar", "D.Yab.Ser.Piy.Araclari\nD.Grup Toplam 0.000 0.00 0.00 0.00 0.00 0.00\nG.Diger Varliklar"),     # a group D
                 ("Fon Portfoy Degeri 0.00 50,000,000.00\n", ""),                                                  # the reading stopped before the end
                 ("C.Grup Toplam 20,000,000.000 0.00 20,000,000.00", "C.Grup Toplam 20,000,000.000 0.00 20,000,000.10")):     # a total misread
        with pytest.raises(ValueError, match="holds foreign shares"):
            funds.parse_report(table.replace(a, b), code="TS6", tickers=tickers)


def test_a_table_printed_wider_than_its_pages_is_put_back_together():
    # the table's lines stop after the repo columns; their last columns follow at the end of the file, a line of figures for each
    left = ("A) HİSSE\nTRYBİRİNCİ SANAYİ 0 AAAAA 0.00 0 100,000.00 19.55 12.10.2026 0.00 0.00\nVE TİCARET A.Ş\n"
            "TRY İKİNCİ GYO A.Ş. 0 BBBBB 0.00 0 150,000.00 66.83 21.10.2026 0.00 0.00\nGRUP TOPLAMI 250,000.00\nB) DEVLET TAHVİLİ\n"
            "TRY HAZİNE 0 TRT010128 0.00 0 100,000.00 95.00 21.10.2026 0.00 0.00\nGRUP TOPLAMI 100,000.00\nFON PORTFÖY DEĞERİ : 20,100,000.00\n"
            "4- FON TOPLAM DEĞERİ TABLOSU\nFON TOPLAM DEĞERİ 20,000,000.00\n5- AY İÇİNDE YAPILAN GİDERLER\nTOPLAM: 42,000.00\n")
    right = ("TOPL\nAM\nGÜNLÜK BR GRUP GÖR\nDEĞER TOPLAM DEĞER (%) TOPLAM E (%))\n15.43 1,543,000.00 8.30% 7.70% 7.72\n60.90 9,135,000.00 49.20% 45.60% 45.68\n"
             "10,678,000.00 53.40% 53.40\n8.00 800,000.00 4.00% 4.00% 4.00\n800,000.00 4.00% 4.00\n")
    strips = SECOND[:SECOND.index("A) HİSSE")] + left + right
    assert funds.parse_report(strips)["holdings"] == funds.parse_report(SECOND)["holdings"]
    with pytest.raises(ValueError, match="no share line could be read"):          # the halves do not pair up: left as it is, unread as before
        funds.parse_report(strips.replace("8.00 800,000.00 4.00% 4.00% 4.00\n", ""))
    with pytest.raises(ValueError, match="does not agree with itself"):           # paired, a lira share line must agree with itself
        funds.parse_report(strips.replace("15.43 1,543,000.00 8.30% 7.70% 7.72\n60.90 9,135,000.00 49.20% 45.60% 45.68",
                                          "60.90 9,135,000.00 49.20% 45.60% 45.68\n15.43 1,543,000.00 8.30% 7.70% 7.72"))


# --------------------------------------------------------------------------- bonus issues: PKART, November 2026
def pkart_stores():
    """PKART's 13.19-for-1 bonus issue: the market priced it on 27 November (82.00 -> 5.83), custody
    counted the new lots from 1 December. RGHT's lots doubled in a rights issue: its price hardly moved."""
    days = pd.bdate_range("2026-10-26", "2026-12-04")
    pk = [65.15 if d <= pd.Timestamp("2026-10-30") else 82.0 if d < pd.Timestamp("2026-11-27") else 5.90 for d in days]
    pk[list(days).index(pd.Timestamp("2026-11-27"))] = 5.83
    rg = [10.0 if d < pd.Timestamp("2026-11-27") else 9.5 for d in days]
    closes = pd.DataFrame({"PKART": pk, "RGHT": rg}, index=days)
    lots = pd.DataFrame([("PKART", "2026-10-30", 11_048_496.28), ("PKART", "2026-11-27", 11_048_496.28), ("PKART", "2026-11-30", 11_048_496.28),
                         ("PKART", "2026-12-01", 145_694_452.36), ("RGHT", "2026-11-26", 1e6), ("RGHT", "2026-12-01", 2e6)],
                        columns=["symbol", "date", "lots"])
    return lots, closes


def test_a_bonus_issue_is_a_lot_step_in_custody_that_the_close_fell_by():
    lots, closes = pkart_stores()
    events = funds.share_events(lots, closes)
    assert events.to_dict("records") == [{"symbol": "PKART", "ex_date": "2026-11-27", "step": "2026-12-01", "ratio": 13.1868}]
    # closes already adjusted for the issue show no fall: no event from them (the report's own price says it, see below)
    flat = closes.assign(PKART=[min(c, 6.22) for c in closes["PKART"]])
    assert funds.share_events(lots, flat).empty and funds.share_events(lots.iloc[:0], closes).empty


def test_a_small_lot_step_next_to_limit_down_days_is_no_bonus_issue():
    # BRMEN, December 2026: lots +10.2% (a rights issue) while the close fell 10% twice in a row; each
    # fall matches the step to a third of it, but an ordinary session can make it
    days = pd.bdate_range("2026-11-24", "2026-12-09")
    px = [5.06 if d < pd.Timestamp("2026-12-03") else 4.56 if d < pd.Timestamp("2026-12-04") else 4.11 for d in days]
    lots = pd.DataFrame([("BRMEN", "2026-12-04", 62_637_988.0), ("BRMEN", "2026-12-07", 69_042_594.0)], columns=["symbol", "date", "lots"])
    assert funds.share_events(lots, pd.DataFrame({"BRMEN": px}, index=days)).empty
    # a 20% bonus issue asks for a fall beyond the daily limit: still found
    bonus = lots.assign(lots=[62_637_988.0, 62_637_988.0 * 1.2])
    priced = [5.06 if d < pd.Timestamp("2026-12-03") else 5.06 / 1.2 for d in days]
    events = funds.share_events(bonus, pd.DataFrame({"BRMEN": priced}, index=days))
    assert events.to_dict("records") == [{"symbol": "BRMEN", "ex_date": "2026-12-03", "step": "2026-12-07", "ratio": 1.2}]


def test_lots_and_custody_shares_are_put_in_the_same_shares_across_a_bonus_issue():
    lots, closes = pkart_stores()
    events = funds.share_events(lots, closes)
    symbols = pd.Series(["PKART", "PKART", "PKART", "OTHER"])
    days = pd.Series(["2026-10-30", "2026-11-30", "2026-12-02", "2026-10-30"])
    snaps = pd.Series(["2026-10-30", "2026-11-30", "2026-12-02", None])
    later, to_custody = funds.event_factors(symbols, days, snaps, events)
    assert list(later) == [13.1868, 1.0, 1.0, 1.0]
    # the 30 November report counts the new lots (its prices are 5.90), the custody snapshot of that day not yet
    assert to_custody[0] == 1.0 and to_custody[1] == pytest.approx(1 / 13.1868) and to_custody[2] == 1.0
    tte = 1_991_221.96 * to_custody[1] / 11_048_496.28 * 100
    assert tte == pytest.approx(1.3667, abs=1e-4)                # not 18.02: 1,991,222 of 145.7 million lots

    # October's 151,001 lots at 65.15 are 1.99 million in today's shares: November's lots are no thirteenfold purchase
    value, nominal = pd.Series([9_837_715.15, 11_748_209.59]), pd.Series([151_001.0, 1_991_221.96])
    adj = funds.restated(value, nominal, pd.Series([65.15, 5.90]), later[:2])
    assert list(adj) == [13.1868, 1.0]
    assert 151_001 * adj[0] == pytest.approx(1_991_221.96, rel=1e-3)
    # closes adjusted for the issue (another machine's history) carry it already: not counted twice
    assert list(funds.restated(value[:1], nominal[:1], pd.Series([65.15 / 13.1868]), later[:1])) == [13.1868]
    # no close but a known later issue: the issue still restates the lots
    assert list(funds.restated(value[:1], nominal[:1], pd.Series([float("nan")]), later[:1])) == [13.1868]


def test_the_serving_restatement_catches_up_with_later_issues_and_only_once():
    events = pd.DataFrame([("PKART", "2026-11-27", "2026-12-01", 13.1868), ("PKART", "2027-02-10", "2027-02-12", 2.0)],
                          columns=["symbol", "ex_date", "step", "ratio"])
    rows = [("TTE", "2026-10", "PKART", 1.0, "2026-10-30"),          # loaded before the issue
            ("TTE", "2026-11", "PKART", 1.0, "2026-11-30"),          # after it: only the February one is still to come
            ("ICZ", "2026-10", "PKART", 13.1868, "2026-10-30"),      # loaded between the two
            ("IJC", "2026-10", "PKART", 26.3736, "2026-10-31"),      # already up to date
            ("ODD", "2026-08", "PKART", 7.0, "2026-08-29"),          # from closes adjusted another way: named, not guessed at
            ("TTE", "2026-10", "OTHER", 1.0, "2026-10-30")]
    updates, same, odd = funds.restate_plan(rows, events)
    assert sorted(updates) == [(2.0, "TTE", "2026-11", "PKART"), (26.3736, "ICZ", "2026-10", "PKART"), (26.3736, "TTE", "2026-10", "PKART")]
    assert same == 1 and len(odd) == 1 and odd[0].startswith("ODD 2026-08 PKART")
    again = [(c, p, s, next((a for a, c2, p2, s2 in updates if (c2, p2, s2) == (c, p, s)), adj), end) for c, p, s, adj, end in rows]
    assert funds.restate_plan(again, events)[0] == []             # a second run changes nothing
