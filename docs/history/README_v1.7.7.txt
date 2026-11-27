Copy XY v1.7.7 GR — διόρθωση + Προσθήκη κατά το editing
======================================================

Reported error:
ERROR 000496: table is being edited
Failed to execute (AddField)

Αιτία και αλλαγή
Η προηγούμενη υλοποίηση έβαζε όλα τα προσωρινά shapefiles κορυφών στον
ίδιο φάκελο/workspace. Το ενεργό editing σε αυτό το workspace μπορεί να
μπλοκάρει AddField στο νέο shapefile. Η Esri δεν επιτρέπει αλλαγές πεδίων
σε πίνακες που συμμετέχουν στο editing.

Κάθε δημιουργία κορυφών χρησιμοποιεί πλέον νέο, απομονωμένο προσωρινό
υποφάκελο. Όλα τα πεδία και οι εγγραφές ολοκληρώνονται πριν την προσθήκη
του layer στον χάρτη. Δεν χρειάζεται να αποθηκευτεί ή να διακοπεί το
ενεργό editing για να δημιουργηθεί το νέο layer σε άλλο workspace.
Το POINT_NO / POINT_NAME παραμένει ίδιο. Η αντιστοίχιση με το πολύγωνο
γίνεται με το ίδιο basename/hash, ώστε να αναγνωρίζονται και layers της
προηγούμενης έκδοσης που βρίσκονται στον αρχικό επίπεδο φάκελο.

Τα παλιά layers αφαιρούνται μόνο μετά από επιτυχημένη δημιουργία και
επιβεβαίωση του νέου layer στον χάρτη. Τα layers με schema lock παραμένουν
στον χάρτη και δεν διαγράφονται. Αν ανανεωθούν οι κορυφές του ίδιου
πολυγώνου ενώ επεξεργάζεστε το παλιό point layer, μπορεί να παραμείνουν
και οι δύο γενιές μέχρι το τέλος του editing. Η αντιγραφή XY/πίνακα
χρησιμοποιεί την πρώτη αντίστοιχη γενιά από το TOC (το νέο μπαίνει TOP).
Για να επεξεργαστείτε POINT_NAME του νέου layer θα χρειαστεί ξεχωριστό
edit session στο δικό του workspace, όπως ισχύει για διαφορετικά folders.

Δεν καλούνται startEditing / stopEditing / Save Edits. Δεν προστέθηκε
UpdateCursor ή άλλη εγγραφή στα πραγματικά polygons. Το EMF rendering,
το embedded .lyr, το icon, το toolbar και το dropdown δεν άλλαξαν.

Manual test ArcMap 10.1
1. Κλείστε όλα τα ArcMap, εγκαταστήστε CopyXY_v1.7.7_GR.esriaddin,
   ανοίξτε και επιβεβαιώστε 1.7.7 στο Customize > Add-In Manager.
2. Δημιουργήστε κορυφές για polygon A. Ξεκινήστε editing στο point layer
   κορυφών του A και αλλάξτε ένα POINT_NAME, χωρίς Stop Editing.
3. Επιλέξτε ΜΟΝΟ polygon B και πατήστε «+ Προσθήκη». Πρέπει να εμφανιστεί
   νέο point layer με POINT_NO / POINT_NAME και σωστές κορυφές/labels,
   χωρίς ERROR 000496. Το A και οι αλλαγές του πρέπει να παραμείνουν.
4. Επαναλάβετε με τρίτο polygon, κρατώντας ενεργό το editing.
5. Δοκιμάστε «+ Προσθήκη» επίσης ενώ κάνετε editing στο polygon layer.
6. Εκτός editing: επαναλάβετε το ίδιο polygon. Πρέπει να ανανεώνεται
   η γενιά του και να διατηρούνται οι κορυφές των άλλων polygons.
7. Εκτός editing: δοκιμάστε custom POINT_NAME, «Αντιγραφή XY», «Πίνακας»
   με/χωρίς αποστάσεις και «Πληροφορίες». Ελέγξτε το EMF περίγραμμα.

Validation
Πέρασαν 6 offline test groups για workspace/schema locks, legacy paths,
custom names, διατήρηση κλειδωμένων layers, ανανέωση και αποτυχία κατά
AddField/InsertCursor/AddLayer. Το παλιό κοινό workspace αναπαράγει
το 000496 στο μοντέλο, ενώ το νέο ανεξάρτητο workspace ολοκληρώνεται.
Πέρασαν επίσης οι 36 προηγούμενοι mocked έλεγχοι EMF γεωμετρίας/text/scale,
cleanup, στατικής σύνταξης και ZIP/XML packaging.
Δεν εκτελέστηκε πραγματικό ArcMap, Windows GDI ή Python 2.7 runtime.
Τα tests είναι mocked· απαιτείται manual επιβεβαίωση στο ArcMap 10.1.

Source zip: Install, Images, config.xml, makeaddin.py και validation.
Τα validation scripts είναι Python 3.12/Pillow και δεν εγκαθίστανται
ούτε εκτελούνται από το ArcMap add-in. Το Install source είναι Python 2.7.

Esri documentation:
https://desktop.arcgis.com/en/arcmap/latest/analyze/executing-tools/rules-for-using-tools-within-an-edit-session.htm
https://desktop.arcgis.com/en/arcmap/10.3/analyze/arcpy-functions/testschemalock.htm
