# Copy XY — ArcMap 10.1 add-in

Python add-in για ArcGIS Desktop 10.1 (Python 2.7) με ελληνικό περιβάλλον. Δουλεύει σε ένα επιλεγμένο πολύγωνο, σε προβολικό σύστημα με μέτρα (π.χ. ΕΓΣΑ87).

Τρέχουσα έκδοση: **1.12.1** (δες `CHANGELOG.md`).

## Λειτουργίες
- **Κορυφές**: point layer με τις κορυφές και ετικέτες POINT_NAME.
- **Αντιγραφή XY**: συντεταγμένες στο Clipboard, με ή χωρίς αποστάσεις.
- **Πίνακας**: πίνακας XY ως vector EMF για επικόλληση στο Layout View.
- **Μήκη πλευρών**: μήκη στο μέσο κάθε πλευράς. Κάθε πάτημα τα ενημερώνει από την τρέχουσα γεωμετρία. Για απόκρυψη ξετσεκάρεις το layer.
- **Απόσταση**: εργαλείο· κλικ κοντά σε δύο κορυφές (πιάνει την κοντινότερη). Shift στο δεύτερο κλικ σβήνει. Η απόσταση εμφανίζεται σε αγκύλες στο layer «Μετρήσεις» και ενημερώνεται με το «Μήκη πλευρών».
- **Σημείο XY**: εργαλείο· κλικ οπουδήποτε στον χάρτη αντιγράφει τις συντεταγμένες του σημείου.
- **Πληροφορίες**, **Βοήθεια**.

Τα πραγματικά polygons διαβάζονται μόνο. Το add-in δεν γράφει ποτέ στα source δεδομένα.

## Δομή
| Διαδρομή | Περιεχόμενο |
|---|---|
| `Install/` | Ο κώδικας του add-in (`copyxy_native_lite.py`, Python 2.7) και το `Copy XY Vertices.lyr` |
| `Images/` | Εικονίδια |
| `config.xml` | Metadata, κουμπιά, toolbar. Εδώ ορίζεται η έκδοση |
| `makeaddin.py` | Φτιάχνει το `.esriaddin` στο `dist/` |
| `tests/` | Offline έλεγχοι (Python 3 + Pillow). Δεν εγκαθίστανται στο ArcMap |
| `docs/history/` | Τα README κάθε παλιάς έκδοσης, με τα manual test checklists |
| `README.txt` | Τα release notes της τρέχουσας έκδοσης. Μπαίνει μέσα στο `.esriaddin` |
| `NOTES.md` | Αποφάσεις σχεδιασμού, κανόνες και backlog |

## Build
```
python makeaddin.py
```
Βγάζει `dist/CopyXY_v<έκδοση>_GR.esriaddin`. Κλείσε όλα τα ArcMap πριν το εγκαταστήσεις και έλεγξε την έκδοση στο Customize > Add-In Manager.

## Tests
Τα tests είναι mocked και δεν εκτελούν ArcMap ή Windows GDI. Θέλουν Python ≤ 3.11 (χρησιμοποιούν `lib2to3`) και Pillow.
```
cd tests
python -m unittest verify_editing verify_copyxy verify_lengths verify_pick verify_measure
```
Τελευταίο αποτέλεσμα: 49 tests OK. Δεν αντικαθιστούν το manual test στο ArcMap 10.1.
