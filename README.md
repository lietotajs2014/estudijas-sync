# estudijas-sync

**Web lapa:** [estudijas.lodelo.de](https://estudijas.lodelo.de)

## Kas tas ir

**estudijas-sync** ir web lapa RTU studentiem, kas seko līdzi **estudijas.rtu.lv**, lai tev nebūtu jāpārbauda katrs kurss atsevišķi. Tā strādā pārlūkā datorā vai telefonā, nekas nav jāinstalē. Nospiežot **Sinhronizēt tagad**, serveris:

- **savāc visus termiņus** (MD, KD, testi, eksāmeni) ar statusu "iesniegts" vai "nav iesniegts" un var tos ielikt **Google kalendārā**. Iesniegtie kļūst zaļi, nokavētie sarkani;
- **parāda, kas jauns**: jauni uzdevumi, pārcelti termiņi, vērtējumi, paziņojumi un faili;
- **atrod konsultāciju laikus** un pasniedzēju e-pastus;
- **atlasa tikai tavu programmu un grupu**, ja vienā kursā ir vairāku grupu uzdevumi;
- **uzskaita visus kursu failus**. Dokumenti netiek lejupielādēti automātiski, tikai tie, ko atzīmē (var arī likt Google Drive).

Paroli lapa nekur neglabā. Tu piesakies ar RTU kontu Microsoft logā tieši lapā (ar Authenticator apstiprinājumu), un serverī paliek tikai šifrēta e-studiju sesija, ko vari izdzēst jebkurā brīdī.

Uzstādīšana serverī: [DEPLOY.md](DEPLOY.md).

---

## Sākums

1. Atver [estudijas.lodelo.de](https://estudijas.lodelo.de) un piesakies ar Google kontu (piekļuve ir tikai atļautajiem e-pastiem).
2. **Iestatījumi → Pieteikties ar RTU kontu.** Ievadi RTU e-pastu un paroli, tad apstiprini Microsoft Authenticator lietotnē.
3. Lapa pati atpazīst tavu programmu un grupu. Pārbaudi tās iestatījumos un, ja vajag, izlabo.
4. Pirmā sinhronizācija sākas uzreiz un aizņem dažas minūtes. Turpmāk spied **Sinhronizēt tagad**, kad gribi atjaunot datus.

---

## Panelis

- **Augšā**: divu nedēļu laika ass ar termiņiem, pēdējās sinhronizācijas laiks un poga **Sinhronizēt tagad** ar progresa joslu.
- **Termiņi**: gaidāmie termiņi (šodien/rīt, šonedēļ, šomēnes, vēlāk).
  - Pagājušie, grupēti pa mēnešiem, parādās pēc pogas **Rādīt pagājušos**. Poga ir sarkana, ja tur ir kaut kas neiesniegts.
  - Uzklikšķinot uz termiņa, atveras logs ar pilnu aprakstu, statusu, failiem un pogām *Atvērt estudijās* un *Atvērt kursu*.
  - Krāsas: **zaļš** = iesniegts/izpildīts, **sarkans** = nokavēts, **pelēks** = pagājis bez statusa.
- **Konsultācijas**: katram kursam pasniedzēji (e-pasts, profils), konsultāciju laiki un vietas.
- **Jaunumi**: kas mainījies pēdējā sinhronizācijā, kā arī visa vēsture.
- **Faili**: visi kursu faili estudijās, sagrupēti pa kursiem.
  - Filtri: kurss, termiņš, tips, statuss.
  - Atzīmē vajadzīgos un spied **Ielādēt atzīmētos**: tad tos var atvērt, saglabāt vai lejupielādēt kā ZIP (un, ja ieslēgts, tie parādās Google Drive mapē "RTU estudijas").
- **Iestatījumi**: RTU konts, tu pats (e-pasts, programma, grupa), Google Drive, kalendārs, atgādinājumi.
- **Help**: instrukcija un žurnāls.

---

## Kalendārs

- **Google Calendar**: *Iestatījumi → Pieslēgt Google Calendar*. Termiņi tiek likti atsevišķā kalendārā "RTU estudijas" un atjaunojas katrā sinhronizācijā.
- **Cits kalendārs** (Outlook, Apple): *Iestatījumi → Kalendārs* ir slepena abonēšanas saite. Kas to zina, redz tavus termiņus; to var nomainīt.
- Atgādinājumus pirms termiņa var iestatīt cik gribi (dienas, stundas, minūtes).

---

## Problēmas

- **Žurnāls**: cilne *Help*.
- **"Sinhronizācija jau notiek"**: pagaidi, kamēr iepriekšējā beidzas.
- **E-studiju piekļuve beigusies** (piemēram, nomainīta parole): augšā parādās **Pieteikties no jauna**. Pietiek ar telefonu.
- **Google kļūdas**: lapa parāda, kas jādara.
