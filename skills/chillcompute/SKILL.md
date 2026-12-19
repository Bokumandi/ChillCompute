---
name: chillcompute
description: ChillCompute. Mesurer et surveiller la chauffe Windows avec HWiNFO64 portable, analyser un CSV de capteurs, corréler throttling CPU, GPU et SSD pendant rendu, encodage HDR10+, IA ou calcul long et recommander des pauses.
---

# ChillCompute — Mesurer un calcul

Exécuter depuis le répertoire du skill avec PowerShell et Python 3.10+. Un CSV existant suffit pour une analyse rétrospective.

1. Dans un fork, vérifier à nouveau les processus actifs, le chemin du CSV et sa fraîcheur. Éviter tout lancement en double. Pour un essai HDR10+, distinguer mesure, injection, remux et décodage de contrôle. Identifier la charge, ses étapes, la machine, le profil secteur, le refroidissement, les autres tâches et les limites constructeur. Conserver les protections matérielles. Les seuils ci-dessous sont un exemple empirique pour un portable, à requalifier par machine. Ne pas lancer de stress ni changer les réglages système.
2. Vérifier la copie avec `./scripts/portable.ps1`. Utiliser HWI_HOME ou -Folder pour un autre répertoire. Si absente, indiquer le chemin et la [source officielle](https://www.hwinfo.com/download/). Ne pas installer ni remplacer automatiquement. Si nécessaire ouvrir avec -Launch en session interactive, laisser l’utilisateur valider UAC. Vérifier la version de toute instance existante.
3. Dans Sensors-only, lancer la journalisation vers un nouveau CSV local à environ 2 s. Garder les capteurs CPU package, throttling et critique par cœur et package, température GPU, température et deux alarmes SMART par disque. Vérifier dans la fenêtre les unités et correspondances des indices affichés (base zéro). FR/EN, °C, Oui/Non ou Yes/No, dates jour-mois-année ou ISO, heures locales 24 h. Refuser les dates ambiguës américaines. Si le schéma diffère, arrêter et qualifier la correspondance. Aucun numéro de colonne fixe.
4. Capturer cinq minutes de référence au repos puis un lot représentatif, la production, les vérifications, la copie réseau et le retour au repos. Horodater séparément chaque phase, pause, reprise, débit et nombre de tâches concurrentes. Garder les journaux privés.

## Démarrage guidé sous Windows

Depuis le dossier du skill, choisir un CSV local dans un répertoire existant et communiquer le chemin exact. Exemple PowerShell pour une nouvelle session interactive autorisée, avec Python dans le PATH.

```powershell
$csv = Join-Path $env:LOCALAPPDATA ("capteurs-{0:yyyyMMdd-HHmmss}.csv" -f (Get-Date))
./scripts/portable.ps1 -Launch -LogPath $csv
```

- Pour une session existante, vérifier le binaire et le chemin actif puis fournir son CSV avec -LogPath sans -Launch. Ne jamais fermer ni écraser la session. Le lanceur attend 120 s par défaut la création du journal non vide. Si le fichier est figé, rester en HOLD et vérifier la fenêtre Capteurs.
- Seul HWiNFO peut demander son élévation normale. Laisser à la personne la validation UAC et les clics dans la fenêtre élevée. Ouvrir Capteurs, régler la cadence à 2 s, démarrer la journalisation au chemin indiqué. Garder Python et la charge sans élévation. Ctrl+C arrête uniquement le lecteur. Un refus, un échec ou une absence de données interdit le démarrage du calcul.
- [Licences HWiNFO](https://www.hwinfo.com/licenses/) et [aide de l’éditeur](https://www.hwinfo.com/forum/threads/automatic-sensor-logging-via-command-line.8407/) consultées pour la journalisation en ligne de commande. Cette capacité Pro reste à qualifier avec une licence adaptée et les options de la version locale. Ne pas présumer que le lancement suffit.
- Vérifier les indices et les unités affichés, y compris les sondes non reconnues. Pour la date utiliser jour/mois/année ou ISO. Le lecteur suit les lignes terminées et leurs heures internes, indépendamment de la date de modification. Sur changement de largeur, créer un journal neuf après stabilisation des périphériques. Ne jamais tronquer des colonnes pour forcer la lecture. Ne pas maintenir le GPU actif sans accord explicite.
- L’historique peut bloquer le démarrage, jamais le valider. Après une alarme CPU critique ou SMART, vérifier le matériel. Uniquement après examen humain, relancer le lecteur avec --live --acknowledge-alarm pour acquitter la dernière alarme mémorisée. Les délais de refroidissement restent obligatoires.
- Un seul lecteur direct par profil Windows. Le fichier %LOCALAPPDATA%/ChillCompute/rest.json conserve localement les repos, alarmes et le temps de calcul estimé à partir des intervalles autorisés. Utiliser le même profil et le même environnement à chaque lancement. Ne pas effacer cet état pour débloquer le lecteur. Les fenêtres statistiques et les paliers adaptatifs ne sont pas restaurés. Après un arrêt de la surveillance, vérifier les journaux antérieurs, toute pause manuelle et les limites encore applicables avant reprise. Si une période est invérifiable, maintenir la pause et requalifier le départ.
- Garder le profil fixe pour les essais supervisés. Le mode --adaptive est expérimental. Un contrôleur externe doit être requalifié avec chaque nouvelle empreinte du lecteur. Surveiller séparément les 30 premières secondes après tout repos supérieur à deux minutes, le régime établi et les pauses. Comparer les limitations, la puissance, les températures et le débit à travail constant. Tester la reprise progressive séparément sans relâcher les protections.

## En direct

Lancer `python -u scripts/watch.py 'D:/logs/run.csv' --live` et conserver la sortie avec Tee-Object. Seules les nouvelles lignes complètes comptent. GO est un avis pour le lot surveillé. HOLD, silence supérieur à neuf secondes, sortie du lecteur ou doute imposent de différer le lot et de mettre le travail en pause par son mécanisme coopératif. Le lecteur ne suspend aucun processus. Ne jamais présenter ce mode comme une protection autonome. Pour automatiser, qualifier séparément un contrôleur propriétaire de tout l’arbre de calcul avec temporisation, pause vérifiable, reprise sans doublon et priorité à la pause manuelle. Sinon rester en supervision humaine, avec lots courts. Ne jamais reprendre sur un ancien GO.

- Attendre trois mesures fraîches distinctes sans limitation, CPU <86, GPU <76 et disques <64 °C. Un trou >9 s ou une sonde perdue invalide la série. Un GPU à zéro maintient HOLD pendant au moins 30 s après le dernier zéro. Le lecteur continue et attend trois confirmations après le repos. En cas de sortie, relancer après correction en respectant tout repos restant.
- Pause de 5 min sur alarme critique ou SMART, CPU ≥94, GPU ≥82 ou disque ≥72 °C. Examiner toute alarme avant reprise. Même pause sur 28 à 30 relevés avec CPU moyen ≥88, GPU toujours ≥76 ou disque le plus chaud toujours ≥66. Après 5 min, surveiller aussi les 150 derniers relevés pour CPU moyen ≥82 ou limitation ≥35 %.
- Commencer à 15 min de travail et 3 min de repos. Après qualification explicite, --adaptive permet 15 puis 30 puis 60 min puis continu surveillé. Pour progresser, exiger au moins 0,46 relevé/s sur le cycle, CPU moyen <78, limitation <10 %, GPU max <76, disque le plus chaud <64, dérive des moyennes des 150 derniers relevés face aux relevés 151–300 ≤4 °C CPU/GPU et ≤5 °C disque le plus chaud. Revenir à 15 min après incident. Ne pas extrapoler une heure stable à une nouvelle charge.

## Bilan

Exécuter `python scripts/watch.py 'D:/logs/run.csv'`. Pour isoler une phase, ajouter --start 2026-01-01T13:00 --end 2026-01-01T14:00 en heure locale, début inclus et fin exclue. Utiliser by_column avec les indices affichés pour distinguer chaque CPU package et chaque disque du maximum instantané du groupe. Pour un export ANSI ajouter --encoding cp1252. Rapporter période et phases, nombre de mesures, trous et retours d’horloge, moyennes par relevé, P95, pics, couverture GPU, compte et fraction de relevés limités, critiques et alarmes disque. Le CPU retient le maximum des sondes sélectionnées, les disques et GPU le maximum de leur groupe. Zéro GPU est indisponible en historique et bloquant en direct. Séparer limitation matérielle, alerte critique et pause préventive. Ne pas convertir des comptes en durée sans intégrer les intervalles valides. Comparer à charge et qualité constantes, pauses incluses. Une pointe isolée ne prouve aucune cause.
