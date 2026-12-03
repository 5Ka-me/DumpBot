"""The built-in vocabulary (docs/features/german.md §2.1): basic A1–A2 words with translations, nouns with article
and plural, verbs with their present tense. Level 1 = the most basic words, 3 = less common. Seeded into ``de_words``
on the first /de; "🔄 Обновить словарь" adds more with the AI.

Line formats (``|`` separated, blank lines and ``#`` comments ignored):
- nouns:  ``article|word|plural|ru|level`` (empty plural: no plural exercise);
- verbs:  ``infinitive|ru|level|ich,du,er,wir,ihr,sie``;
- others: ``word|ru|pos|level`` (pos: adj | adv | phrase | other).
Translations: variants separated by ``;``, a part in parentheses is optional when the answer is checked.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import Final

PERSONS: Final[tuple[str, ...]] = ("ich", "du", "er/sie/es", "wir", "ihr", "sie/Sie")
ARTICLES: Final[tuple[str, ...]] = ("der", "die", "das")
POS: Final[tuple[str, ...]] = ("noun", "verb", "adj", "adv", "phrase", "other")


@dataclass(frozen=True)
class Word:
    de: str
    ru: str
    pos: str
    level: int
    article: str | None = None
    plural: str | None = None
    forms: tuple[str, ...] | None = None


NOUNS: Final = """
# level 1
der|Mann|Männer|мужчина|1
die|Frau|Frauen|женщина; жена|1
das|Kind|Kinder|ребёнок|1
der|Vater|Väter|отец|1
die|Mutter|Mütter|мать|1
der|Bruder|Brüder|брат|1
die|Schwester|Schwestern|сестра|1
der|Sohn|Söhne|сын|1
die|Tochter|Töchter|дочь|1
die|Familie|Familien|семья|1
der|Freund|Freunde|друг|1
die|Freundin|Freundinnen|подруга|1
das|Haus|Häuser|дом|1
die|Wohnung|Wohnungen|квартира|1
das|Zimmer|Zimmer|комната|1
die|Küche|Küchen|кухня|1
das|Bett|Betten|кровать|1
der|Tisch|Tische|стол|1
der|Stuhl|Stühle|стул|1
die|Tür|Türen|дверь|1
das|Fenster|Fenster|окно|1
die|Lampe|Lampen|лампа|1
das|Auto|Autos|машина; автомобиль|1
der|Bus|Busse|автобус|1
der|Zug|Züge|поезд|1
das|Fahrrad|Fahrräder|велосипед|1
die|Straße|Straßen|улица|1
die|Stadt|Städte|город|1
das|Land|Länder|страна|1
die|Schule|Schulen|школа|1
die|Arbeit|Arbeiten|работа|1
das|Buch|Bücher|книга|1
der|Stift|Stifte|ручка; карандаш|1
das|Heft|Hefte|тетрадь|1
die|Zeitung|Zeitungen|газета|1
der|Brief|Briefe|письмо|1
das|Handy|Handys|мобильный телефон; телефон; мобильник|1
der|Computer|Computer|компьютер|1
das|Wasser||вода|1
der|Kaffee||кофе|1
der|Tee||чай|1
die|Milch||молоко|1
das|Brot|Brote|хлеб|1
die|Butter||масло (сливочное)|1
der|Käse||сыр|1
das|Fleisch||мясо|1
der|Fisch|Fische|рыба|1
das|Ei|Eier|яйцо|1
der|Apfel|Äpfel|яблоко|1
die|Banane|Bananen|банан|1
die|Kartoffel|Kartoffeln|картофель; картошка|1
der|Saft|Säfte|сок|1
das|Bier|Biere|пиво|1
der|Wein|Weine|вино|1
der|Zucker||сахар|1
das|Salz||соль|1
der|Hund|Hunde|собака; пёс|1
die|Katze|Katzen|кошка; кот|1
der|Vogel|Vögel|птица|1
das|Pferd|Pferde|лошадь; конь|1
der|Baum|Bäume|дерево|1
die|Blume|Blumen|цветок|1
die|Sonne||солнце|1
der|Mond|Monde|луна|1
der|Regen||дождь|1
der|Schnee||снег|1
das|Wetter||погода|1
der|Tag|Tage|день|1
die|Nacht|Nächte|ночь|1
der|Morgen|Morgen|утро|1
der|Abend|Abende|вечер|1
die|Woche|Wochen|неделя|1
der|Monat|Monate|месяц|1
das|Jahr|Jahre|год|1
die|Stunde|Stunden|час|1
die|Minute|Minuten|минута|1
die|Uhr|Uhren|часы|1
die|Zeit|Zeiten|время|1
der|Kopf|Köpfe|голова|1
die|Hand|Hände|рука; кисть руки|1
der|Fuß|Füße|ступня; стопа|1
das|Auge|Augen|глаз|1
das|Ohr|Ohren|ухо|1
der|Mund|Münder|рот|1
die|Nase|Nasen|нос|1
das|Herz|Herzen|сердце|1
der|Arzt|Ärzte|врач; доктор|1
der|Lehrer|Lehrer|учитель|1
der|Name|Namen|имя; название|1
das|Geld||деньги|1
der|Preis|Preise|цена|1
der|Laden|Läden|лавка; магазин|1
der|Markt|Märkte|рынок|1
das|Geschäft|Geschäfte|магазин; дело|1
die|Bank|Banken|банк|1
das|Restaurant|Restaurants|ресторан|1
das|Hotel|Hotels|гостиница; отель|1
der|Bahnhof|Bahnhöfe|вокзал|1
der|Flughafen|Flughäfen|аэропорт|1
das|Meer|Meere|море|1
der|See|Seen|озеро|1
der|Berg|Berge|гора|1
der|Fluss|Flüsse|река|1
die|Kleidung||одежда|1
die|Hose|Hosen|брюки; штаны|1
das|Hemd|Hemden|рубашка|1
die|Jacke|Jacken|куртка|1
der|Schuh|Schuhe|ботинок; туфля|1
die|Tasche|Taschen|сумка; карман|1
der|Schlüssel|Schlüssel|ключ|1
die|Frage|Fragen|вопрос|1
die|Antwort|Antworten|ответ|1
das|Wort|Wörter|слово|1
die|Sprache|Sprachen|язык (речь)|1
die|Musik||музыка|1
das|Spiel|Spiele|игра|1
der|Film|Filme|фильм|1
das|Bild|Bilder|картина; изображение|1
das|Foto|Fotos|фото; фотография|1
die|Farbe|Farben|цвет; краска|1
das|Essen||еда|1
das|Frühstück||завтрак|1
das|Mittagessen||обед|1
das|Abendessen||ужин|1
der|Hunger||голод|1
der|Durst||жажда|1
die|Tasse|Tassen|чашка|1
das|Glas|Gläser|стакан|1
der|Teller|Teller|тарелка|1
der|Löffel|Löffel|ложка|1
das|Messer|Messer|нож|1
die|Gabel|Gabeln|вилка|1
die|Flasche|Flaschen|бутылка|1
# level 2
der|Großvater|Großväter|дедушка|2
die|Großmutter|Großmütter|бабушка|2
der|Nachbar|Nachbarn|сосед|2
der|Kollege|Kollegen|коллега|2
der|Chef|Chefs|начальник; шеф|2
die|Firma|Firmen|фирма; компания|2
das|Büro|Büros|офис; бюро|2
der|Termin|Termine|встреча (назначенная); приём|2
die|Reise|Reisen|поездка; путешествие|2
der|Urlaub|Urlaube|отпуск|2
das|Ticket|Tickets|билет|2
die|Fahrkarte|Fahrkarten|проездной билет|2
der|Koffer|Koffer|чемодан|2
die|Haltestelle|Haltestellen|остановка|2
die|Ecke|Ecken|угол|2
der|Platz|Plätze|площадь; место|2
die|Brücke|Brücken|мост|2
die|Kirche|Kirchen|церковь|2
das|Krankenhaus|Krankenhäuser|больница|2
die|Apotheke|Apotheken|аптека|2
die|Post||почта|2
das|Museum|Museen|музей|2
der|Park|Parks|парк|2
der|Garten|Gärten|сад|2
der|Wald|Wälder|лес|2
das|Dorf|Dörfer|деревня|2
die|Wand|Wände|стена|2
der|Boden|Böden|пол|2
die|Decke|Decken|одеяло; потолок|2
der|Schrank|Schränke|шкаф|2
das|Sofa|Sofas|диван|2
der|Kühlschrank|Kühlschränke|холодильник|2
die|Treppe|Treppen|лестница|2
der|Aufzug|Aufzüge|лифт|2
das|Bad|Bäder|ванная; ванна|2
die|Dusche|Duschen|душ|2
der|Spiegel|Spiegel|зеркало|2
das|Problem|Probleme|проблема|2
die|Idee|Ideen|идея|2
der|Plan|Pläne|план|2
die|Nummer|Nummern|номер|2
die|Adresse|Adressen|адрес|2
die|Nachricht|Nachrichten|сообщение; новость|2
die|Rechnung|Rechnungen|счёт|2
der|Fehler|Fehler|ошибка|2
die|Hilfe||помощь|2
das|Gesicht|Gesichter|лицо|2
der|Arm|Arme|рука (от плеча)|2
das|Bein|Beine|нога|2
der|Rücken|Rücken|спина|2
der|Bauch|Bäuche|живот|2
der|Zahn|Zähne|зуб|2
das|Haar|Haare|волос; волосы|2
die|Krankheit|Krankheiten|болезнь|2
das|Fieber||температура (жар); жар|2
die|Tablette|Tabletten|таблетка|2
der|Sport||спорт|2
der|Ball|Bälle|мяч|2
das|Lied|Lieder|песня|2
das|Konzert|Konzerte|концерт|2
das|Kino|Kinos|кино; кинотеатр|2
das|Theater|Theater|театр|2
die|Geschichte|Geschichten|история; рассказ|2
der|Frühling||весна|2
der|Sommer|Sommer|лето|2
der|Herbst||осень|2
der|Winter|Winter|зима|2
der|Montag|Montage|понедельник|2
der|Dienstag|Dienstage|вторник|2
der|Mittwoch|Mittwoche|среда|2
der|Donnerstag|Donnerstage|четверг|2
der|Freitag|Freitage|пятница|2
der|Samstag|Samstage|суббота|2
der|Sonntag|Sonntage|воскресенье|2
das|Wochenende|Wochenenden|выходные|2
der|Geburtstag|Geburtstage|день рождения|2
das|Geschenk|Geschenke|подарок|2
die|Party|Partys|вечеринка|2
der|Gast|Gäste|гость|2
die|Einladung|Einladungen|приглашение|2
der|Himmel|Himmel|небо|2
der|Wind|Winde|ветер|2
die|Luft||воздух|2
das|Feuer|Feuer|огонь|2
die|Erde||земля|2
der|Stein|Steine|камень|2
das|Tier|Tiere|животное|2
die|Kuh|Kühe|корова|2
das|Schwein|Schweine|свинья|2
die|Maus|Mäuse|мышь|2
das|Gemüse||овощи|2
das|Obst||фрукты|2
die|Tomate|Tomaten|помидор; томат|2
die|Zwiebel|Zwiebeln|лук; луковица|2
der|Reis||рис|2
die|Suppe|Suppen|суп|2
der|Kuchen|Kuchen|пирог; торт|2
die|Schokolade|Schokoladen|шоколад|2
das|Eis||мороженое; лёд|2
die|Wurst|Würste|колбаса|2
das|Huhn|Hühner|курица|2
der|Supermarkt|Supermärkte|супермаркет|2
die|Kasse|Kassen|касса|2
die|Größe|Größen|размер|2
das|Kleid|Kleider|платье|2
der|Rock|Röcke|юбка|2
der|Mantel|Mäntel|пальто|2
der|Hut|Hüte|шляпа|2
die|Brille|Brillen|очки|2
der|Regenschirm|Regenschirme|зонт; зонтик|2
die|Universität|Universitäten|университет|2
der|Student|Studenten|студент|2
die|Prüfung|Prüfungen|экзамен|2
die|Aufgabe|Aufgaben|задание; задача|2
die|Übung|Übungen|упражнение|2
der|Kurs|Kurse|курс|2
die|Klasse|Klassen|класс|2
die|Seite|Seiten|страница; сторона|2
der|Satz|Sätze|предложение (фраза); фраза|2
der|Text|Texte|текст|2
die|Welt|Welten|мир; свет|2
der|Mensch|Menschen|человек|2
der|Junge|Jungen|мальчик|2
das|Mädchen|Mädchen|девочка|2
das|Baby|Babys|младенец; малыш|2
der|Ehemann|Ehemänner|муж|2
# level 3
die|Erfahrung|Erfahrungen|опыт|3
die|Meinung|Meinungen|мнение|3
der|Grund|Gründe|причина; основание|3
die|Möglichkeit|Möglichkeiten|возможность|3
die|Entscheidung|Entscheidungen|решение (выбор)|3
die|Lösung|Lösungen|решение (задачи)|3
der|Vertrag|Verträge|договор; контракт|3
die|Versicherung|Versicherungen|страховка; страхование|3
die|Steuer|Steuern|налог|3
das|Gehalt|Gehälter|зарплата; оклад|3
die|Miete|Mieten|арендная плата; квартплата|3
der|Vermieter|Vermieter|арендодатель|3
die|Behörde|Behörden|ведомство; учреждение|3
das|Formular|Formulare|бланк; анкета; формуляр|3
der|Ausweis|Ausweise|удостоверение личности; удостоверение|3
der|Pass|Pässe|паспорт|3
die|Gesundheit||здоровье|3
die|Umwelt||окружающая среда|3
die|Gesellschaft|Gesellschaften|общество; компания|3
die|Wirtschaft||экономика; хозяйство|3
die|Regierung|Regierungen|правительство|3
das|Gesetz|Gesetze|закон|3
die|Bedeutung|Bedeutungen|значение|3
die|Erklärung|Erklärungen|объяснение|3
das|Beispiel|Beispiele|пример|3
der|Unterschied|Unterschiede|разница; различие|3
das|Ziel|Ziele|цель|3
der|Erfolg|Erfolge|успех|3
die|Gefahr|Gefahren|опасность|3
der|Unfall|Unfälle|авария; несчастный случай|3
die|Erinnerung|Erinnerungen|воспоминание; напоминание|3
das|Gefühl|Gefühle|чувство|3
die|Angst|Ängste|страх|3
die|Freude|Freuden|радость|3
das|Glück||счастье; удача|3
der|Schmerz|Schmerzen|боль|3
die|Ruhe||покой; тишина|3
der|Lärm||шум|3
der|Verkehr||дорожное движение; транспорт|3
die|Verspätung|Verspätungen|опоздание; задержка|3
die|Abfahrt|Abfahrten|отправление; отъезд|3
die|Ankunft|Ankünfte|прибытие; приезд|3
der|Eingang|Eingänge|вход|3
der|Ausgang|Ausgänge|выход|3
die|Kreuzung|Kreuzungen|перекрёсток|3
die|Umleitung|Umleitungen|объезд|3
die|Bestellung|Bestellungen|заказ|3
die|Lieferung|Lieferungen|доставка; поставка|3
das|Angebot|Angebote|предложение (товара, услуги); акция|3
die|Quittung|Quittungen|квитанция; чек|3
der|Kunde|Kunden|клиент; покупатель|3
die|Werkstatt|Werkstätten|мастерская|3
das|Werkzeug|Werkzeuge|инструмент|3
der|Strom||электричество; ток|3
die|Heizung|Heizungen|отопление; батарея|3
der|Müll||мусор|3
"""

VERBS: Final = """
# level 1
sein|быть|1|bin,bist,ist,sind,seid,sind
haben|иметь|1|habe,hast,hat,haben,habt,haben
machen|делать|1|mache,machst,macht,machen,macht,machen
gehen|идти; ходить|1|gehe,gehst,geht,gehen,geht,gehen
kommen|приходить; приезжать|1|komme,kommst,kommt,kommen,kommt,kommen
wohnen|жить (проживать)|1|wohne,wohnst,wohnt,wohnen,wohnt,wohnen
heißen|называться; зваться|1|heiße,heißt,heißt,heißen,heißt,heißen
sprechen|говорить|1|spreche,sprichst,spricht,sprechen,sprecht,sprechen
lernen|учить; учиться|1|lerne,lernst,lernt,lernen,lernt,lernen
arbeiten|работать|1|arbeite,arbeitest,arbeitet,arbeiten,arbeitet,arbeiten
essen|есть; кушать|1|esse,isst,isst,essen,esst,essen
trinken|пить|1|trinke,trinkst,trinkt,trinken,trinkt,trinken
schlafen|спать|1|schlafe,schläfst,schläft,schlafen,schlaft,schlafen
spielen|играть|1|spiele,spielst,spielt,spielen,spielt,spielen
lesen|читать|1|lese,liest,liest,lesen,lest,lesen
schreiben|писать|1|schreibe,schreibst,schreibt,schreiben,schreibt,schreiben
sehen|видеть|1|sehe,siehst,sieht,sehen,seht,sehen
hören|слышать; слушать|1|höre,hörst,hört,hören,hört,hören
kaufen|покупать|1|kaufe,kaufst,kauft,kaufen,kauft,kaufen
fahren|ехать; ездить|1|fahre,fährst,fährt,fahren,fahrt,fahren
geben|давать|1|gebe,gibst,gibt,geben,gebt,geben
nehmen|брать|1|nehme,nimmst,nimmt,nehmen,nehmt,nehmen
finden|находить|1|finde,findest,findet,finden,findet,finden
lieben|любить|1|liebe,liebst,liebt,lieben,liebt,lieben
kochen|готовить; варить|1|koche,kochst,kocht,kochen,kocht,kochen
# level 2
werden|становиться|2|werde,wirst,wird,werden,werdet,werden
können|мочь; уметь|2|kann,kannst,kann,können,könnt,können
wollen|хотеть|2|will,willst,will,wollen,wollt,wollen
müssen|быть должным; надо|2|muss,musst,muss,müssen,müsst,müssen
dürfen|иметь право; можно|2|darf,darfst,darf,dürfen,dürft,dürfen
sollen|быть должным (по указанию); следует|2|soll,sollst,soll,sollen,sollt,sollen
mögen|нравиться; любить|2|mag,magst,mag,mögen,mögt,mögen
wissen|знать (факт)|2|weiß,weißt,weiß,wissen,wisst,wissen
kennen|знать (быть знакомым)|2|kenne,kennst,kennt,kennen,kennt,kennen
helfen|помогать|2|helfe,hilfst,hilft,helfen,helft,helfen
laufen|бегать; идти пешком|2|laufe,läufst,läuft,laufen,lauft,laufen
tragen|носить; нести|2|trage,trägst,trägt,tragen,tragt,tragen
treffen|встречать|2|treffe,triffst,trifft,treffen,trefft,treffen
fragen|спрашивать|2|frage,fragst,fragt,fragen,fragt,fragen
antworten|отвечать|2|antworte,antwortest,antwortet,antworten,antwortet,antworten
warten|ждать|2|warte,wartest,wartet,warten,wartet,warten
bleiben|оставаться|2|bleibe,bleibst,bleibt,bleiben,bleibt,bleiben
brauchen|нуждаться; нужно|2|brauche,brauchst,braucht,brauchen,braucht,brauchen
bezahlen|платить; оплачивать|2|bezahle,bezahlst,bezahlt,bezahlen,bezahlt,bezahlen
suchen|искать|2|suche,suchst,sucht,suchen,sucht,suchen
zeigen|показывать|2|zeige,zeigst,zeigt,zeigen,zeigt,zeigen
öffnen|открывать|2|öffne,öffnest,öffnet,öffnen,öffnet,öffnen
schließen|закрывать|2|schließe,schließt,schließt,schließen,schließt,schließen
denken|думать|2|denke,denkst,denkt,denken,denkt,denken
glauben|верить; полагать|2|glaube,glaubst,glaubt,glauben,glaubt,glauben
verstehen|понимать|2|verstehe,verstehst,versteht,verstehen,versteht,verstehen
reisen|путешествовать|2|reise,reist,reist,reisen,reist,reisen
tanzen|танцевать|2|tanze,tanzt,tanzt,tanzen,tanzt,tanzen
# level 3
vergessen|забывать|3|vergesse,vergisst,vergisst,vergessen,vergesst,vergessen
empfehlen|рекомендовать; советовать|3|empfehle,empfiehlst,empfiehlt,empfehlen,empfehlt,empfehlen
waschen|мыть; стирать|3|wasche,wäschst,wäscht,waschen,wascht,waschen
halten|держать; останавливаться|3|halte,hältst,hält,halten,haltet,halten
lassen|оставлять; позволять|3|lasse,lässt,lässt,lassen,lasst,lassen
fallen|падать|3|falle,fällst,fällt,fallen,fallt,fallen
schlagen|бить; ударять|3|schlage,schlägst,schlägt,schlagen,schlagt,schlagen
sterben|умирать|3|sterbe,stirbst,stirbt,sterben,sterbt,sterben
werfen|бросать; кидать|3|werfe,wirfst,wirft,werfen,werft,werfen
vergleichen|сравнивать|3|vergleiche,vergleichst,vergleicht,vergleichen,vergleicht,vergleichen
erklären|объяснять|3|erkläre,erklärst,erklärt,erklären,erklärt,erklären
bestellen|заказывать|3|bestelle,bestellst,bestellt,bestellen,bestellt,bestellen
mieten|снимать; арендовать|3|miete,mietest,mietet,mieten,mietet,mieten
rechnen|считать; вычислять|3|rechne,rechnest,rechnet,rechnen,rechnet,rechnen
erzählen|рассказывать|3|erzähle,erzählst,erzählt,erzählen,erzählt,erzählen
benutzen|пользоваться; использовать|3|benutze,benutzt,benutzt,benutzen,benutzt,benutzen
gewinnen|выигрывать; побеждать|3|gewinne,gewinnst,gewinnt,gewinnen,gewinnt,gewinnen
verlieren|терять; проигрывать|3|verliere,verlierst,verliert,verlieren,verliert,verlieren
beginnen|начинать|3|beginne,beginnst,beginnt,beginnen,beginnt,beginnen
versuchen|пытаться; пробовать|3|versuche,versuchst,versucht,versuchen,versucht,versuchen
"""

OTHERS: Final = """
# level 1
gut|хороший; хорошо|adj|1
schlecht|плохой; плохо|adj|1
groß|большой|adj|1
klein|маленький|adj|1
neu|новый|adj|1
alt|старый|adj|1
jung|молодой|adj|1
schön|красивый; прекрасный|adj|1
heiß|горячий; жаркий|adj|1
kalt|холодный|adj|1
warm|тёплый|adj|1
schnell|быстрый; быстро|adj|1
langsam|медленный; медленно|adj|1
teuer|дорогой|adj|1
billig|дешёвый|adj|1
lang|длинный|adj|1
kurz|короткий|adj|1
rot|красный|adj|1
blau|синий; голубой|adj|1
grün|зелёный|adj|1
gelb|жёлтый|adj|1
schwarz|чёрный|adj|1
weiß|белый|adj|1
viel|много|adv|1
wenig|мало|adv|1
heute|сегодня|adv|1
morgen|завтра|adv|1
gestern|вчера|adv|1
jetzt|сейчас; теперь|adv|1
hier|здесь; тут|adv|1
dort|там|adv|1
immer|всегда|adv|1
nie|никогда|adv|1
oft|часто|adv|1
auch|тоже; также|adv|1
sehr|очень|adv|1
ja|да|other|1
nein|нет|other|1
bitte|пожалуйста|other|1
danke|спасибо|other|1
ich|я|other|1
du|ты|other|1
wir|мы|other|1
wer|кто|other|1
was|что|other|1
wo|где|other|1
wann|когда|other|1
warum|почему|other|1
wie|как|other|1
woher|откуда|other|1
wohin|куда|other|1
eins|один|other|1
zwei|два|other|1
drei|три|other|1
vier|четыре|other|1
fünf|пять|other|1
sechs|шесть|other|1
sieben|семь|other|1
acht|восемь|other|1
neun|девять|other|1
zehn|десять|other|1
elf|одиннадцать|other|1
zwölf|двенадцать|other|1
zwanzig|двадцать|other|1
hundert|сто|other|1
Guten Morgen|доброе утро|phrase|1
Guten Tag|добрый день; здравствуйте|phrase|1
Guten Abend|добрый вечер|phrase|1
Gute Nacht|спокойной ночи|phrase|1
Hallo|привет; здравствуй|phrase|1
Tschüss|пока|phrase|1
Auf Wiedersehen|до свидания|phrase|1
Wie geht's?|как дела?|phrase|1
Entschuldigung|извините; простите|phrase|1
Bis morgen|до завтра|phrase|1
Willkommen|добро пожаловать|phrase|1
Ich verstehe nicht|я не понимаю|phrase|1
Ich weiß nicht|я не знаю|phrase|1
# level 2
müde|усталый|adj|2
krank|больной|adj|2
gesund|здоровый|adj|2
glücklich|счастливый|adj|2
traurig|грустный; печальный|adj|2
leicht|лёгкий; легко|adj|2
schwer|тяжёлый; трудный|adj|2
einfach|простой; просто|adj|2
richtig|правильный; правильно|adj|2
falsch|неправильный; неверный|adj|2
fertig|готовый|adj|2
frei|свободный|adj|2
voll|полный|adj|2
leer|пустой|adj|2
laut|громкий; громко|adj|2
leise|тихий; тихо|adj|2
wichtig|важный|adj|2
interessant|интересный|adj|2
langweilig|скучный|adj|2
freundlich|дружелюбный; приветливый|adj|2
hungrig|голодный|adj|2
sauber|чистый|adj|2
schmutzig|грязный|adj|2
dunkel|тёмный|adj|2
hell|светлый|adj|2
nah|близкий; близко|adj|2
weit|далёкий; далеко|adj|2
früh|рано; ранний|adv|2
spät|поздно; поздний|adv|2
bald|скоро|adv|2
manchmal|иногда|adv|2
zusammen|вместе|adv|2
allein|один (в одиночестве); одна|adv|2
Wie viel kostet das?|сколько это стоит?|phrase|2
Wie spät ist es?|который час?|phrase|2
Alles klar|всё ясно; понятно|phrase|2
Keine Ahnung|понятия не имею|phrase|2
Gern geschehen|не за что; пожалуйста (в ответ на спасибо)|phrase|2
Ich habe Hunger|я голоден; я хочу есть|phrase|2
Ich komme aus Russland|я из России|phrase|2
# level 3
pünktlich|пунктуальный; вовремя|adj|3
ehrlich|честный; честно|adj|3
gefährlich|опасный|adj|3
sicher|уверенный; безопасный; конечно|adj|3
bequem|удобный|adj|3
notwendig|необходимый|adj|3
zufrieden|довольный|adj|3
verheiratet|женатый; замужем; замужняя|adj|3
ledig|холостой; незамужняя|adj|3
wahrscheinlich|вероятно|adv|3
sofort|сразу; немедленно|adv|3
trotzdem|тем не менее; всё равно|adv|3
ziemlich|довольно|adv|3
genug|достаточно|adv|3
besonders|особенно|adv|3
eigentlich|вообще-то; собственно|adv|3
deshalb|поэтому|adv|3
vielleicht|может быть; возможно|adv|3
außerdem|кроме того|adv|3
ungefähr|примерно; приблизительно|adv|3
"""


def _lines(block: str) -> list[list[str]]:
    rows = []
    for line in block.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rows.append([part.strip() for part in line.split("|")])
    return rows


@cache
def words() -> tuple[Word, ...]:
    """The whole built-in vocabulary, in a stable order (level, then as listed)."""
    out: list[Word] = []
    for article, de, plural, ru, level in _lines(NOUNS):
        out.append(Word(de=de, ru=ru, pos="noun", level=int(level), article=article, plural=plural or None))
    for de, ru, level, forms in _lines(VERBS):
        out.append(Word(de=de, ru=ru, pos="verb", level=int(level), forms=tuple(f.strip() for f in forms.split(","))))
    for de, ru, pos, level in _lines(OTHERS):
        out.append(Word(de=de, ru=ru, pos=pos, level=int(level)))
    return tuple(sorted(out, key=lambda w: w.level))
