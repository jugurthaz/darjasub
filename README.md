# DarjaSub

Un outil local pour relire les sous-titres d'une vidéo en darja algérienne, en français et en anglais avant publication. Il détecte les fichiers ou segments manquants dans un lot, même si les versions ont des minutages différents. Il signale aussi des problèmes de timing et des lignes mêlant arabe et alphabet latin dont le sens d'affichage mérite une vérification.

## Essayer en une minute

1. Décompresse `DarjaSub-0.1.0.zip`.
2. Ouvre un terminal dans le dossier `DarjaSub-0.1.0`. Il faut Python 3.10 ou plus récent. Rien à installer en plus, pas de compte ni d'API.
3. Lance la démo. Sur Windows, remplace `python3` par `py -3` si nécessaire.

```console
python3 darjasub.py --manifest examples/demo/lot.json --track arq=examples/demo/arq.vtt --track fr=examples/demo/fr.vtt --track en=examples/demo/en.vtt
```

Résultat attendu : `3 track(s) checked, 9 cue(s), 0 error(s), 0 warning(s).` Tous les sous-titres de démonstration sont fictifs.

## Vérifier ses propres fichiers

**Un SRT seulement :**

```console
python3 darjasub.py --track "arq=mes sous-titres.srt" --max-cps 18
```

`arq` désigne ici l'arabe algérien ; `ar` et `ar-DZ` activent aussi les avertissements droite-à-gauche. L'outil ne déduit pas la langue du texte.

**Plusieurs langues :** indique un `--track langue=fichier` par version. Le manifeste JSON indique quelles langues et quels segments sont attendus :

```json
{
  "required_tracks": ["arq", "fr", "en"],
  "expected_ids": ["intro", "astuce", "fin"]
}
```

Dans chaque WebVTT, ajoute le même identifiant de segment sur la ligne qui précède son horodatage. Exemple :

```vtt
WEBVTT

astuce
00:03.100 --> 00:07.400
Et si on mettait un peu de citron ?
```

- Les positions et durées peuvent varier selon la langue. DarjaSub vérifie la présence et l'ordre des identifiants, pas l'alignement des minutages entre versions, le sens du texte ou la fidélité de la traduction.
- Si tes fichiers n'ont pas d'identifiants communs, mets `"expected_ids": []` pour vérifier seulement les langues requises et la qualité de chaque fichier. Pour du SRT, seuls les index numériques sont utilisables comme identifiants, et seulement s'ils ont été volontairement calés sur les mêmes segments.
- Le dossier `examples/review` contient un cas fictif avec des problèmes. Essaie-le avec la commande ci-dessous : elle signale notamment une version et des segments manquants, une lecture rapide, un chevauchement et une ligne mixte à prévisualiser.

```console
python3 darjasub.py --manifest examples/demo/lot.json --track arq=examples/review/arq.vtt --track fr=examples/review/fr.vtt
```

## Ce que les messages signifient

- **Erreurs :** fichier illisible, format de timing incorrect, piste sans blocs de sous-titres lisibles, durée négative ou nulle, piste ou segment requis manquant.
- **Avertissements :** identifiant répété, ordre inhabituel, chevauchement, débit élevé, texte vide, ou direction à vérifier. Les chevauchements peuvent être intentionnels : utilise `--allow-overlap` pour ne pas les signaler.
- La limite de débit par défaut (20 caractères par seconde) est un point de départ, pas une règle officielle ni une mesure de la lisibilité. Le compteur est approximatif : il ignore les marques combinantes et les caractères de contrôle.
- Les alertes droite-à-gauche sont des indices, pas des défauts prouvés. Vérifie-les dans ton lecteur ou ton export final. L'outil ne réécrit pas les fichiers, ne teste pas la police ou l'affichage du lecteur et n'est pas un validateur complet des spécifications. Entrées UTF-8 avec ou sans BOM, 8 Mio maximum par fichier.

Tu peux ajouter `--format json` pour lire le rapport dans un script. Les codes de sortie : `0` s'il n'y a pas d'erreur, `1` pour des avertissements avec `--strict`, `2` pour une erreur (fichier, rapport ou commande). Le terminal et le JSON n'affichent pas le texte des sous-titres, mais le rapport peut contenir des identifiants de segments ou un chemin signalé en cas d'erreur.

## Tests

```console
python3 -m unittest discover -s tests -v
```

Référence de format : [WebVTT, W3C](https://www.w3.org/TR/webvtt1/).
