"""Plain Unicode country flags for buttons and message text — every country.

Why plain and not Premium?  The flag pack (``EMOJI_IDS/RestrictedEmoji.txt``)
is *restricted* custom emoji: Telegram accepts the id but never renders it on
bot messages, so a flag wrapped in ``<tg-emoji emoji-id=…>`` (or sent as
``icon_custom_emoji_id``) simply disappears — which is exactly why country
lists looked flag-less.  A plain Unicode flag renders on every client, inside
message text and inside inline-button text, so country lists use that.

Set ``PREMIUM_FLAGS=1`` to render flags as ``<tg-emoji>`` instead — only do that
when the bot really owns a *non-restricted* flag pack (see ``premium_flag_tag``).

Coverage is the whole world: all **249** ISO 3166-1 countries and territories
(``COUNTRY_NAMES``) plus their official names, alpha-3 codes, provider
spellings, subdivisions (England / Scotland / Wales) and common suffixes such as
"Virtual" or "Numbers".  Everything else in the bot keeps its Premium emoji;
only flags stay plain.
"""

from __future__ import annotations

import os
import re
import unicodedata

from rich_messages import strip_plain_emoji

# Flags built from two regional-indicator symbols (🇮🇳 = I + N).
_REGIONAL = re.compile(r"[\U0001F1E6-\U0001F1FF]")

# England / Scotland / Wales are tag-sequence flags, not regional indicators.
SUBDIVISION_FLAGS = {
    "england": "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F",
    "scotland": "\U0001F3F4\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F",
    "wales": "\U0001F3F4\U000E0067\U000E0062\U000E0077\U000E006C\U000E0073\U000E007F",
}

# ---------------------------------------------------------------------------
#  Complete ISO 3166-1 table (249 countries + territories).  ``COUNTRY_NAMES``
#  holds the label the bot shows; the alias/alpha-3 tables below hold every
#  other spelling a provider may send.
# ---------------------------------------------------------------------------
COUNTRY_NAMES = {
    "AD": "Andorra", "AE": "UAE", "AF": "Afghanistan", "AG": "Antigua & Barbuda",
    "AI": "Anguilla", "AL": "Albania", "AM": "Armenia", "AO": "Angola",
    "AQ": "Antarctica", "AR": "Argentina", "AS": "American Samoa", "AT": "Austria",
    "AU": "Australia", "AW": "Aruba", "AX": "\u00c5land Islands", "AZ": "Azerbaijan",
    "BA": "Bosnia & Herzegovina", "BB": "Barbados", "BD": "Bangladesh", "BE": "Belgium",
    "BF": "Burkina Faso", "BG": "Bulgaria", "BH": "Bahrain", "BI": "Burundi",
    "BJ": "Benin", "BL": "St. Barth\u00e9lemy", "BM": "Bermuda", "BN": "Brunei",
    "BO": "Bolivia", "BQ": "Caribbean Netherlands", "BR": "Brazil", "BS": "Bahamas",
    "BT": "Bhutan", "BV": "Bouvet Island", "BW": "Botswana", "BY": "Belarus",
    "BZ": "Belize", "CA": "Canada", "CC": "Cocos (Keeling) Islands", "CD": "Congo (DRC)",
    "CF": "Central African Republic", "CG": "Congo (Republic)", "CH": "Switzerland", "CI": "C\u00f4te d'Ivoire",
    "CK": "Cook Islands", "CL": "Chile", "CM": "Cameroon", "CN": "China",
    "CO": "Colombia", "CR": "Costa Rica", "CU": "Cuba", "CV": "Cabo Verde",
    "CW": "Cura\u00e7ao", "CX": "Christmas Island", "CY": "Cyprus", "CZ": "Czechia",
    "DE": "Germany", "DJ": "Djibouti", "DK": "Denmark", "DM": "Dominica",
    "DO": "Dominican Republic", "DZ": "Algeria", "EC": "Ecuador", "EE": "Estonia",
    "EG": "Egypt", "EH": "Western Sahara", "ER": "Eritrea", "ES": "Spain",
    "ET": "Ethiopia", "FI": "Finland", "FJ": "Fiji", "FK": "Falkland Islands",
    "FM": "Micronesia", "FO": "Faroe Islands", "FR": "France", "GA": "Gabon",
    "GB": "UK", "GD": "Grenada", "GE": "Georgia", "GF": "French Guiana",
    "GG": "Guernsey", "GH": "Ghana", "GI": "Gibraltar", "GL": "Greenland",
    "GM": "Gambia", "GN": "Guinea", "GP": "Guadeloupe", "GQ": "Equatorial Guinea",
    "GR": "Greece", "GS": "South Georgia", "GT": "Guatemala", "GU": "Guam",
    "GW": "Guinea-Bissau", "GY": "Guyana", "HK": "Hong Kong", "HM": "Heard & McDonald Islands",
    "HN": "Honduras", "HR": "Croatia", "HT": "Haiti", "HU": "Hungary",
    "ID": "Indonesia", "IE": "Ireland", "IL": "Israel", "IM": "Isle of Man",
    "IN": "India", "IO": "British Indian Ocean Territory", "IQ": "Iraq", "IR": "Iran",
    "IS": "Iceland", "IT": "Italy", "JE": "Jersey", "JM": "Jamaica",
    "JO": "Jordan", "JP": "Japan", "KE": "Kenya", "KG": "Kyrgyzstan",
    "KH": "Cambodia", "KI": "Kiribati", "KM": "Comoros", "KN": "St. Kitts & Nevis",
    "KP": "North Korea", "KR": "South Korea", "KW": "Kuwait", "KY": "Cayman Islands",
    "KZ": "Kazakhstan", "LA": "Laos", "LB": "Lebanon", "LC": "St. Lucia",
    "LI": "Liechtenstein", "LK": "Sri Lanka", "LR": "Liberia", "LS": "Lesotho",
    "LT": "Lithuania", "LU": "Luxembourg", "LV": "Latvia", "LY": "Libya",
    "MA": "Morocco", "MC": "Monaco", "MD": "Moldova", "ME": "Montenegro",
    "MF": "St. Martin", "MG": "Madagascar", "MH": "Marshall Islands", "MK": "North Macedonia",
    "ML": "Mali", "MM": "Myanmar", "MN": "Mongolia", "MO": "Macau",
    "MP": "Northern Mariana Islands", "MQ": "Martinique", "MR": "Mauritania", "MS": "Montserrat",
    "MT": "Malta", "MU": "Mauritius", "MV": "Maldives", "MW": "Malawi",
    "MX": "Mexico", "MY": "Malaysia", "MZ": "Mozambique", "NA": "Namibia",
    "NC": "New Caledonia", "NE": "Niger", "NF": "Norfolk Island", "NG": "Nigeria",
    "NI": "Nicaragua", "NL": "Netherlands", "NO": "Norway", "NP": "Nepal",
    "NR": "Nauru", "NU": "Niue", "NZ": "New Zealand", "OM": "Oman",
    "PA": "Panama", "PE": "Peru", "PF": "French Polynesia", "PG": "Papua New Guinea",
    "PH": "Philippines", "PK": "Pakistan", "PL": "Poland", "PM": "St. Pierre & Miquelon",
    "PN": "Pitcairn Islands", "PR": "Puerto Rico", "PS": "Palestine", "PT": "Portugal",
    "PW": "Palau", "PY": "Paraguay", "QA": "Qatar", "RE": "R\u00e9union",
    "RO": "Romania", "RS": "Serbia", "RU": "Russia", "RW": "Rwanda",
    "SA": "Saudi Arabia", "SB": "Solomon Islands", "SC": "Seychelles", "SD": "Sudan",
    "SE": "Sweden", "SG": "Singapore", "SH": "St. Helena", "SI": "Slovenia",
    "SJ": "Svalbard & Jan Mayen", "SK": "Slovakia", "SL": "Sierra Leone", "SM": "San Marino",
    "SN": "Senegal", "SO": "Somalia", "SR": "Suriname", "SS": "South Sudan",
    "ST": "Sao Tome & Principe", "SV": "El Salvador", "SX": "Sint Maarten", "SY": "Syria",
    "SZ": "Eswatini", "TC": "Turks & Caicos Islands", "TD": "Chad", "TF": "French Southern Territories",
    "TG": "Togo", "TH": "Thailand", "TJ": "Tajikistan", "TK": "Tokelau",
    "TL": "Timor-Leste", "TM": "Turkmenistan", "TN": "Tunisia", "TO": "Tonga",
    "TR": "T\u00fcrkiye", "TT": "Trinidad & Tobago", "TV": "Tuvalu", "TW": "Taiwan",
    "TZ": "Tanzania", "UA": "Ukraine", "UG": "Uganda", "UM": "U.S. Outlying Islands",
    "US": "USA", "UY": "Uruguay", "UZ": "Uzbekistan", "VA": "Vatican City",
    "VC": "St. Vincent & Grenadines", "VE": "Venezuela", "VG": "British Virgin Islands", "VI": "U.S. Virgin Islands",
    "VN": "Vietnam", "VU": "Vanuatu", "WF": "Wallis & Futuna", "WS": "Samoa",
    "YE": "Yemen", "YT": "Mayotte", "ZA": "South Africa", "ZM": "Zambia",
    "ZW": "Zimbabwe",
}

OFFICIAL_NAMES = {
    "arab republic of egypt": "EG", "argentine republic": "AR", "bolivarian republic of venezuela": "VE",
    "bolivia plurinational state of": "BO", "bonaire sint eustatius and saba": "BQ", "brunei darussalam": "BN",
    "commonwealth of dominica": "DM", "commonwealth of the bahamas": "BS", "commonwealth of the northern mariana islands": "MP",
    "congo": "CG", "congo the democratic republic of the": "CD", "czech republic": "CZ",
    "democratic people s republic of korea": "KP", "democratic republic of sao tome and principe": "ST", "democratic republic of timor leste": "TL",
    "democratic socialist republic of sri lanka": "LK", "eastern republic of uruguay": "UY", "falkland islands malvinas": "FK",
    "federal democratic republic of ethiopia": "ET", "federal democratic republic of nepal": "NP", "federal republic of germany": "DE",
    "federal republic of nigeria": "NG", "federal republic of somalia": "SO", "federated states of micronesia": "FM",
    "federative republic of brazil": "BR", "french republic": "FR", "gabonese republic": "GA",
    "grand duchy of luxembourg": "LU", "hashemite kingdom of jordan": "JO", "heard island and mcdonald islands": "HM",
    "hellenic republic": "GR", "holy see vatican city state": "VA", "hong kong special administrative region of china": "HK",
    "independent state of papua new guinea": "PG", "independent state of samoa": "WS", "iran islamic republic of": "IR",
    "islamic republic of afghanistan": "AF", "islamic republic of iran": "IR", "islamic republic of mauritania": "MR",
    "islamic republic of pakistan": "PK", "italian republic": "IT", "kingdom of bahrain": "BH",
    "kingdom of belgium": "BE", "kingdom of bhutan": "BT", "kingdom of cambodia": "KH",
    "kingdom of denmark": "DK", "kingdom of eswatini": "SZ", "kingdom of lesotho": "LS",
    "kingdom of morocco": "MA", "kingdom of norway": "NO", "kingdom of saudi arabia": "SA",
    "kingdom of spain": "ES", "kingdom of sweden": "SE", "kingdom of thailand": "TH",
    "kingdom of the netherlands": "NL", "kingdom of tonga": "TO", "korea democratic people s republic of": "KP",
    "korea republic of": "KR", "kyrgyz republic": "KG", "lao people s democratic republic": "LA",
    "lebanese republic": "LB", "macao": "MO", "macao special administrative region of china": "MO",
    "micronesia federated states of": "FM", "moldova republic of": "MD", "palestine state of": "PS",
    "people s democratic republic of algeria": "DZ", "people s republic of bangladesh": "BD", "people s republic of china": "CN",
    "pitcairn": "PN", "plurinational state of bolivia": "BO", "portuguese republic": "PT",
    "principality of andorra": "AD", "principality of liechtenstein": "LI", "principality of monaco": "MC",
    "republic of albania": "AL", "republic of angola": "AO", "republic of armenia": "AM",
    "republic of austria": "AT", "republic of azerbaijan": "AZ", "republic of belarus": "BY",
    "republic of benin": "BJ", "republic of bosnia and herzegovina": "BA", "republic of botswana": "BW",
    "republic of bulgaria": "BG", "republic of burundi": "BI", "republic of cabo verde": "CV",
    "republic of cameroon": "CM", "republic of chad": "TD", "republic of chile": "CL",
    "republic of colombia": "CO", "republic of costa rica": "CR", "republic of cote d ivoire": "CI",
    "republic of croatia": "HR", "republic of cuba": "CU", "republic of cyprus": "CY",
    "republic of djibouti": "DJ", "republic of ecuador": "EC", "republic of el salvador": "SV",
    "republic of equatorial guinea": "GQ", "republic of estonia": "EE", "republic of fiji": "FJ",
    "republic of finland": "FI", "republic of ghana": "GH", "republic of guatemala": "GT",
    "republic of guinea": "GN", "republic of guinea bissau": "GW", "republic of guyana": "GY",
    "republic of haiti": "HT", "republic of honduras": "HN", "republic of iceland": "IS",
    "republic of india": "IN", "republic of indonesia": "ID", "republic of iraq": "IQ",
    "republic of kazakhstan": "KZ", "republic of kenya": "KE", "republic of kiribati": "KI",
    "republic of latvia": "LV", "republic of liberia": "LR", "republic of lithuania": "LT",
    "republic of madagascar": "MG", "republic of malawi": "MW", "republic of maldives": "MV",
    "republic of mali": "ML", "republic of malta": "MT", "republic of mauritius": "MU",
    "republic of moldova": "MD", "republic of mozambique": "MZ", "republic of myanmar": "MM",
    "republic of namibia": "NA", "republic of nauru": "NR", "republic of nicaragua": "NI",
    "republic of north macedonia": "MK", "republic of palau": "PW", "republic of panama": "PA",
    "republic of paraguay": "PY", "republic of peru": "PE", "republic of poland": "PL",
    "republic of san marino": "SM", "republic of senegal": "SN", "republic of serbia": "RS",
    "republic of seychelles": "SC", "republic of sierra leone": "SL", "republic of singapore": "SG",
    "republic of slovenia": "SI", "republic of south africa": "ZA", "republic of south sudan": "SS",
    "republic of suriname": "SR", "republic of tajikistan": "TJ", "republic of the congo": "CG",
    "republic of the gambia": "GM", "republic of the marshall islands": "MH", "republic of the niger": "NE",
    "republic of the philippines": "PH", "republic of the sudan": "SD", "republic of trinidad and tobago": "TT",
    "republic of tunisia": "TN", "republic of turkiye": "TR", "republic of uganda": "UG",
    "republic of uzbekistan": "UZ", "republic of vanuatu": "VU", "republic of yemen": "YE",
    "republic of zambia": "ZM", "republic of zimbabwe": "ZW", "russian federation": "RU",
    "rwandese republic": "RW", "saint barthelemy": "BL", "saint helena ascension and tristan da cunha": "SH",
    "saint kitts and nevis": "KN", "saint lucia": "LC", "saint martin french part": "MF",
    "saint pierre and miquelon": "PM", "saint vincent and the grenadines": "VC", "sint maarten dutch part": "SX",
    "slovak republic": "SK", "socialist republic of viet nam": "VN", "south georgia and the south sandwich islands": "GS",
    "state of israel": "IL", "state of kuwait": "KW", "state of qatar": "QA",
    "sultanate of oman": "OM", "swiss confederation": "CH", "syrian arab republic": "SY",
    "taiwan province of china": "TW", "tanzania united republic of": "TZ", "the state of eritrea": "ER",
    "the state of palestine": "PS", "togolese republic": "TG", "union of the comoros": "KM",
    "united arab emirates": "AE", "united kingdom": "GB", "united kingdom of great britain and northern ireland": "GB",
    "united mexican states": "MX", "united republic of tanzania": "TZ", "united states": "US",
    "united states minor outlying islands": "UM", "united states of america": "US", "venezuela bolivarian republic of": "VE",
    "viet nam": "VN", "virgin islands british": "VG", "virgin islands of the united states": "VI",
    "virgin islands u s": "VI",
}

ALPHA3_TO_ALPHA2 = {
    "AND": "AD", "ARE": "AE", "AFG": "AF", "ATG": "AG", "AIA": "AI", "ALB": "AL", "ARM": "AM", "AGO": "AO",
    "ATA": "AQ", "ARG": "AR", "ASM": "AS", "AUT": "AT", "AUS": "AU", "ABW": "AW", "ALA": "AX", "AZE": "AZ",
    "BIH": "BA", "BRB": "BB", "BGD": "BD", "BEL": "BE", "BFA": "BF", "BGR": "BG", "BHR": "BH", "BDI": "BI",
    "BEN": "BJ", "BLM": "BL", "BMU": "BM", "BRN": "BN", "BOL": "BO", "BES": "BQ", "BRA": "BR", "BHS": "BS",
    "BTN": "BT", "BVT": "BV", "BWA": "BW", "BLR": "BY", "BLZ": "BZ", "CAN": "CA", "CCK": "CC", "COD": "CD",
    "CAF": "CF", "COG": "CG", "CHE": "CH", "CIV": "CI", "COK": "CK", "CHL": "CL", "CMR": "CM", "CHN": "CN",
    "COL": "CO", "CRI": "CR", "CUB": "CU", "CPV": "CV", "CUW": "CW", "CXR": "CX", "CYP": "CY", "CZE": "CZ",
    "DEU": "DE", "DJI": "DJ", "DNK": "DK", "DMA": "DM", "DOM": "DO", "DZA": "DZ", "ECU": "EC", "EST": "EE",
    "EGY": "EG", "ESH": "EH", "ERI": "ER", "ESP": "ES", "ETH": "ET", "FIN": "FI", "FJI": "FJ", "FLK": "FK",
    "FSM": "FM", "FRO": "FO", "FRA": "FR", "GAB": "GA", "GBR": "GB", "GRD": "GD", "GEO": "GE", "GUF": "GF",
    "GGY": "GG", "GHA": "GH", "GIB": "GI", "GRL": "GL", "GMB": "GM", "GIN": "GN", "GLP": "GP", "GNQ": "GQ",
    "GRC": "GR", "SGS": "GS", "GTM": "GT", "GUM": "GU", "GNB": "GW", "GUY": "GY", "HKG": "HK", "HMD": "HM",
    "HND": "HN", "HRV": "HR", "HTI": "HT", "HUN": "HU", "IDN": "ID", "IRL": "IE", "ISR": "IL", "IMN": "IM",
    "IND": "IN", "IOT": "IO", "IRQ": "IQ", "IRN": "IR", "ISL": "IS", "ITA": "IT", "JEY": "JE", "JAM": "JM",
    "JOR": "JO", "JPN": "JP", "KEN": "KE", "KGZ": "KG", "KHM": "KH", "KIR": "KI", "COM": "KM", "KNA": "KN",
    "PRK": "KP", "KOR": "KR", "KWT": "KW", "CYM": "KY", "KAZ": "KZ", "LAO": "LA", "LBN": "LB", "LCA": "LC",
    "LIE": "LI", "LKA": "LK", "LBR": "LR", "LSO": "LS", "LTU": "LT", "LUX": "LU", "LVA": "LV", "LBY": "LY",
    "MAR": "MA", "MCO": "MC", "MDA": "MD", "MNE": "ME", "MAF": "MF", "MDG": "MG", "MHL": "MH", "MKD": "MK",
    "MLI": "ML", "MMR": "MM", "MNG": "MN", "MAC": "MO", "MNP": "MP", "MTQ": "MQ", "MRT": "MR", "MSR": "MS",
    "MLT": "MT", "MUS": "MU", "MDV": "MV", "MWI": "MW", "MEX": "MX", "MYS": "MY", "MOZ": "MZ", "NAM": "NA",
    "NCL": "NC", "NER": "NE", "NFK": "NF", "NGA": "NG", "NIC": "NI", "NLD": "NL", "NOR": "NO", "NPL": "NP",
    "NRU": "NR", "NIU": "NU", "NZL": "NZ", "OMN": "OM", "PAN": "PA", "PER": "PE", "PYF": "PF", "PNG": "PG",
    "PHL": "PH", "PAK": "PK", "POL": "PL", "SPM": "PM", "PCN": "PN", "PRI": "PR", "PSE": "PS", "PRT": "PT",
    "PLW": "PW", "PRY": "PY", "QAT": "QA", "REU": "RE", "ROU": "RO", "SRB": "RS", "RUS": "RU", "RWA": "RW",
    "SAU": "SA", "SLB": "SB", "SYC": "SC", "SDN": "SD", "SWE": "SE", "SGP": "SG", "SHN": "SH", "SVN": "SI",
    "SJM": "SJ", "SVK": "SK", "SLE": "SL", "SMR": "SM", "SEN": "SN", "SOM": "SO", "SUR": "SR", "SSD": "SS",
    "STP": "ST", "SLV": "SV", "SXM": "SX", "SYR": "SY", "SWZ": "SZ", "TCA": "TC", "TCD": "TD", "ATF": "TF",
    "TGO": "TG", "THA": "TH", "TJK": "TJ", "TKL": "TK", "TLS": "TL", "TKM": "TM", "TUN": "TN", "TON": "TO",
    "TUR": "TR", "TTO": "TT", "TUV": "TV", "TWN": "TW", "TZA": "TZ", "UKR": "UA", "UGA": "UG", "UMI": "UM",
    "USA": "US", "URY": "UY", "UZB": "UZ", "VAT": "VA", "VCT": "VC", "VEN": "VE", "VGB": "VG", "VIR": "VI",
    "VNM": "VN", "VUT": "VU", "WLF": "WF", "WSM": "WS", "YEM": "YE", "MYT": "YT", "ZAF": "ZA", "ZMB": "ZM",
    "ZWE": "ZW",
}

# Names the provider maps spell differently from the ISO names used elsewhere.
EXTRA_ALIASES = {
    "united states of america": "US",
    "united states": "US",
    "usa": "US",
    "america": "US",
    "us virgin islands": "VI",
    "united kingdom": "GB",
    "great britain": "GB",
    "uk": "GB",
    "england": "GB",
    "united arab emirates": "AE",
    "uae": "AE",
    "emirates": "AE",
    "south korea": "KR",
    "korea south": "KR",
    "north korea": "KP",
    "korea north": "KP",
    "republic of korea": "KR",
    "russia": "RU",
    "russian federation": "RU",
    "czech republic": "CZ",
    "czechia": "CZ",
    "ivory coast": "CI",
    "cote d ivoire": "CI",
    "cote divoire": "CI",
    "korea republic of": "KR",
    "korea democratic peoples republic of": "KP",
    "iran islamic republic of": "IR",
    "syrian arab republic": "SY",
    "viet nam": "VN",
    "bolivia plurinational state of": "BO",
    "venezuela bolivarian republic of": "VE",
    "tanzania united republic of": "TZ",
    "moldova republic of": "MD",
    "lao peoples democratic republic": "LA",
    "brunei darussalam": "BN",
    "hong kong sar": "HK",
    "macao sar": "MO",
    "taiwan province of china": "TW",
    "palestine state of": "PS",
    "czechia czech republic": "CZ",
    "turkiye turkey": "TR",
    "congo": "CG",
    "republic of the congo": "CG",
    "congo republic": "CG",
    "dr congo": "CD",
    "congo drc": "CD",
    "democratic republic of the congo": "CD",
    "drc": "CD",
    "macedonia": "MK",
    "north macedonia": "MK",
    "swaziland": "SZ",
    "eswatini": "SZ",
    "cape verde": "CV",
    "cabo verde": "CV",
    "burma": "MM",
    "myanmar": "MM",
    "laos": "LA",
    "moldova": "MD",
    "turkey": "TR",
    "turkiye": "TR",
    "vatican": "VA",
    "vatican city": "VA",
    "palestine": "PS",
    "taiwan": "TW",
    "hong kong": "HK",
    "macau": "MO",
    "macao": "MO",
    "brunei": "BN",
    "syria": "SY",
    "iran": "IR",
    "bolivia": "BO",
    "venezuela": "VE",
    "tanzania": "TZ",
    "vietnam": "VN",
    "guinea bissau": "GW",
    "timor leste": "TL",
    "east timor": "TL",
    "sao tome": "ST",
    "sao tome and principe": "ST",
    "sao tome principe": "ST",
    "st kitts": "KN",
    "st kitts and nevis": "KN",
    "st lucia": "LC",
    "st vincent": "VC",
    "st vincent and grenadines": "VC",
    "st vincent and the grenadines": "VC",
    "saint vincent and grenadines": "VC",
    "st helena": "SH",
    "st barthelemy": "BL",
    "st martin": "MF",
    "st pierre and miquelon": "PM",
    "reunion": "RE",
    "curacao": "CW",
    "saint barthelemy": "BL",
    "ussr": "RU",
    # Provider / marketplace spellings seen in the shops.
    "central african rep": "CF",
    "central african republic": "CF",
    "dominican rep": "DO",
    "dominican republic": "DO",
    "bosnia": "BA",
    "bosnia and herzegovina": "BA",
    "caribbean netherlands": "BQ",
    "bonaire": "BQ",
    "british indian ocean territory": "IO",
    "british virgin islands": "VG",
    "us outlying islands": "UM",
    "heard and mcdonald islands": "HM",
    "heard island and mcdonald islands": "HM",
    "south georgia and the south sandwich islands": "GS",
    "svalbard and jan mayen": "SJ",
    "turks and caicos": "TC",
    "turks and caicos islands": "TC",
    "wallis and futuna": "WF",
    "wallis futuna": "WF",
    "western sahara": "EH",
    "saint helena": "SH",
    "saint kitts and nevis": "KN",
    "saint lucia": "LC",
    "saint pierre and miquelon": "PM",
    "sint maarten": "SX",
    "sint maarten dutch part": "SX",
    "saint martin french part": "MF",
    "falkland islands malvinas": "FK",
    "holy see vatican city state": "VA",
    "virgin islands british": "VG",
    "virgin islands us": "VI",
    "micronesia federated states of": "FM",
    "south sudan": "SS",
    "kosovo": "XK",
}

# Words that never decide which country a row is about.
_STOPWORDS = frozenset({
    "of", "the", "and", "a", "an", "de", "la", "el",
    "republic", "rep", "islands", "island", "isl", "territory", "territories",
    "democratic", "peoples", "people", "state", "states", "federation",
    "federated", "province", "part", "union", "united", "commonwealth",
})
# Trailing words that only describe the stock, never the country.
_STOCK_SUFFIXES = (
    "virtual numbers", "virtual number", "virtual", "numbers", "number",
    "sim", "esim", "lines", "line", "stock", "accounts", "account",
)

_NAME_TO_ALPHA2: dict[str, str] = {}
_SIGNATURE_TO_ALPHA2: dict[str, str] = {}
_ALPHA3_TO_ALPHA2: dict[str, str] = {}
_PREFIX_KEYS: list[tuple[str, str]] = []


def _fold(text: str) -> str:
    """Lower-case and strip accents (Côte d'Ivoire → cote d ivoire)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _norm(name: object) -> str:
    """Loose country-name key: no emoji, punctuation, accents or spacing noise."""
    text = _fold(strip_plain_emoji(str(name or "")))
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _signature(key: str) -> str:
    """The deciding words of a name: ``congo drc`` → ``congo drc``."""
    tokens = [t for t in key.split() if t not in _STOPWORDS]
    if not tokens:
        tokens = key.split()
    return " ".join(tokens)


def _register_alias(key: str, alpha2: str) -> None:
    key = _norm(key)
    if not key or not alpha2:
        return
    alpha2 = alpha2.upper()
    _NAME_TO_ALPHA2.setdefault(key, alpha2)
    _SIGNATURE_TO_ALPHA2.setdefault(_signature(key), alpha2)


def _build_maps() -> None:
    if _NAME_TO_ALPHA2:
        return
    # 1. Curated provider spellings win over the generated tables.
    for name, alpha2 in EXTRA_ALIASES.items():
        _register_alias(name, alpha2)
    for name in SUBDIVISION_FLAGS:
        _NAME_TO_ALPHA2.setdefault(name, name)
        _SIGNATURE_TO_ALPHA2.setdefault(name, name)
    # 2. The bot's own display names (what the country lists actually show).
    for alpha2, name in COUNTRY_NAMES.items():
        _register_alias(name, alpha2)
    # 3. Regional-indicator pairs for every ISO code (guaranteed complete).
    for alpha2 in COUNTRY_NAMES:
        pair = "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in alpha2.upper())
        _NAME_TO_ALPHA2.setdefault(_norm(pair), alpha2)
    # 4. ISO official / common names (Bolivia, Plurinational State of …).
    for name, alpha2 in OFFICIAL_NAMES.items():
        _register_alias(name, alpha2)
    # 5. Server 3 owns the master alpha-3 → alpha-2 table for the bot.
    try:  # imported lazily: server3 imports rich_messages and this module is tiny
        from server3 import LZT_COUNTRY_MAP  # noqa: WPS433 (runtime import on purpose)

        for a3, (a2, name) in LZT_COUNTRY_MAP.items():
            _register_alias(name, a2)
            if a3 and a2:
                _ALPHA3_TO_ALPHA2.setdefault(a3.upper(), a2.upper())
    except Exception:  # pragma: no cover - only when server3 is unavailable
        pass
    for a3, a2 in ALPHA3_TO_ALPHA2.items():
        _ALPHA3_TO_ALPHA2.setdefault(a3.upper(), a2.upper())
    # Longest first: "United Arab Emirates" must win before "United".
    for key in sorted(_NAME_TO_ALPHA2, key=len, reverse=True):
        _PREFIX_KEYS.append((key, _NAME_TO_ALPHA2[key]))


def countries() -> dict[str, str]:
    """Every supported country: ``{"IN": "India", …}`` (249 entries)."""
    return dict(COUNTRY_NAMES)


def is_flag(text: str) -> bool:
    """True when ``text`` contains a (regional-indicator or subdivision) flag."""
    raw = str(text or "")
    if raw and any(raw.strip() == flag for flag in SUBDIVISION_FLAGS.values()):
        return True
    return bool(_REGIONAL.search(raw))


def alpha2_for(name: object, code: object = None) -> str:
    """Best-effort ISO alpha-2 code for a country name/code, else ``""``."""
    _build_maps()
    # An explicit code from the provider is the most reliable answer.
    hint = _norm(code)
    if hint:
        if hint in SUBDIVISION_FLAGS:
            return hint
        if hint.upper() in _ALPHA3_TO_ALPHA2:
            return _ALPHA3_TO_ALPHA2[hint.upper()]
        if len(hint) == 2 and hint.isalpha() and hint.upper() in COUNTRY_NAMES:
            return hint.upper()
    key = _norm(name)
    if not key:
        return ""
    if key in SUBDIVISION_FLAGS:
        return key
    found = _NAME_TO_ALPHA2.get(key)
    if found:
        return found
    if len(key) == 2 and key.isalpha() and key.upper() in COUNTRY_NAMES:
        return key.upper()
    if key.upper() in _ALPHA3_TO_ALPHA2:
        return _ALPHA3_TO_ALPHA2[key.upper()]
    # "United States Virtual Numbers" → drop the stock words and retry.
    trimmed = key
    for suffix in _STOCK_SUFFIXES:
        if trimmed.endswith(" " + suffix):
            trimmed = trimmed[: -len(suffix) - 1].strip()
    if trimmed != key:
        found = _NAME_TO_ALPHA2.get(trimmed)
        if found:
            return found
    # Same country, different filler words ("Central African Rep.").
    found = _SIGNATURE_TO_ALPHA2.get(_signature(trimmed))
    if found:
        return found
    # A longer provider label that starts with a country name.
    for prefix, alpha2 in _PREFIX_KEYS:
        if trimmed.startswith(prefix + " ") or trimmed == prefix:
            return alpha2
    # Last chance: every deciding word of the row is part of one country name.
    tokens = set(_signature(trimmed).split())
    best = ""
    for candidate, alpha2 in _NAME_TO_ALPHA2.items():
        words = set(_signature(candidate).split())
        if words and words <= tokens and len(words) > len(best.split()):
            best = candidate
            chosen = alpha2
    if best:
        return chosen
    return ""


# Codes Telegram's own flag pack carries that are not ISO countries.
EXTRA_CODES = frozenset({"XK", "EU", "UN", "IC"})


def is_known_code(a2: object) -> bool:
    """True for a real country code (ISO 3166-1 or a known non-ISO one)."""
    code = str(a2 or "").strip().upper()
    return len(code) == 2 and code.isalpha() and (code in COUNTRY_NAMES
                                                  or code in EXTRA_CODES)


def _from_alpha2(a2: str) -> str:
    a2 = str(a2 or "").strip()
    if not a2:
        return ""
    if a2.lower() in SUBDIVISION_FLAGS:
        return SUBDIVISION_FLAGS[a2.lower()]
    if len(a2) == 2 and a2.isalpha():
        return "".join(chr(0x1F1E6 + ord(ch.upper()) - ord("A")) for ch in a2)
    return ""


def flag_for_code(code: object) -> str:
    """Plain flag for an ISO alpha-2 / alpha-3 code (``""`` when invalid)."""
    _build_maps()
    key = _norm(code)
    if not key:
        return ""
    if key.lower() in SUBDIVISION_FLAGS:
        return SUBDIVISION_FLAGS[key.lower()]
    if len(key) == 2 and key.isalpha():
        return _from_alpha2(key.upper()) if is_known_code(key) else ""
    return _from_alpha2(_ALPHA3_TO_ALPHA2.get(key.upper(), ""))


def flag(name: object, code: object = None) -> str:
    """Plain Unicode flag for a country (``""`` when the name is unknown)."""
    return flag_for_code(alpha2_for(name, code))


def label(name: object, code: object = None) -> str:
    """``"🇮🇳 India"`` for a country-list row; the bare name when unknown."""
    clean = re.sub(r"\s+", " ", strip_plain_emoji(str(name or ""))).strip(" ·-")
    emoji = flag(name, code) or flag(clean) or flag_for_code(code)
    if not emoji:
        return clean or "Country"
    return f"{emoji} {clean}" if clean else emoji


def strip_flags(text: str) -> str:
    """Remove plain flags (for surfaces that cannot render emoji at all)."""
    out = str(text or "")
    for flag_text in SUBDIVISION_FLAGS.values():
        out = out.replace(flag_text, "")
    return _REGIONAL.sub("", out)


# ---------------------------------------------------------------------------
#  Optional Premium flags
# ---------------------------------------------------------------------------
# Telegram only renders a custom emoji when the pack it comes from is *not*
# restricted.  The bundled private-use flag pack is restricted, so its IDs are
# skipped by default and the plain Unicode flag is used (it always renders).
# Point ``PREMIUM_FLAGS`` at 1 only when the bot owns a usable flag pack.
FLAGS_AS_PREMIUM = os.getenv("PREMIUM_FLAGS", "").strip().lower() in {"1", "true", "yes", "on"}


def premium_flag_tag(name: object, code: object = None) -> str:
    """``<tg-emoji emoji-id="…">🇮🇳</tg-emoji>`` when Premium flags are enabled."""
    plain = flag(name, code)
    if not plain or not FLAGS_AS_PREMIUM:
        return plain
    try:
        from rich_messages import RESTRICTED_FLAG_UNICODE_IDS, RESTRICTED_FLAG_EMOJI_IDS

        emoji_id = (RESTRICTED_FLAG_UNICODE_IDS.get(plain)
                    or RESTRICTED_FLAG_EMOJI_IDS.get(alpha2_for(name, code)))
    except Exception:  # pragma: no cover - rich_messages is always importable
        return plain
    if not emoji_id:
        return plain
    return f'<tg-emoji emoji-id="{emoji_id}">{plain}</tg-emoji>'


__all__ = [
    "ALPHA3_TO_ALPHA2",
    "COUNTRY_NAMES",
    "EXTRA_ALIASES",
    "FLAGS_AS_PREMIUM",
    "OFFICIAL_NAMES",
    "EXTRA_CODES",
    "SUBDIVISION_FLAGS",
    "alpha2_for",
    "countries",
    "flag",
    "flag_for_code",
    "is_flag",
    "is_known_code",
    "label",
    "premium_flag_tag",
    "strip_flags",
]
