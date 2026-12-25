# ChillCompute — Gestion thermique des calculs IA avec HWiNFO et Codex

Skill Codex pour mesurer la chauffe pendant un calcul Windows et décider quand faire une pause. Analyse locale avec Python 3.10+ standard. Aucune commande de suspension ni transmission réseau.

Copier le dossier [chillcompute](skills/chillcompute/SKILL.md) de skills dans le répertoire skills de Codex, puis ouvrir une nouvelle session. Exemple de demande « Utilise $chillcompute pour comparer la chauffe des deux encodages et compter les limitations CPU. »

Utiliser [HWiNFO Portable](https://www.hwinfo.com/download/) selon sa licence. L’exécutable propriétaire reste externe. Le lanceur vérifie la version x64 8.61-6145 et son empreinte locale avant lancement. Définir HWI_HOME pour changer le répertoire par défaut C:\Exe-dll-tools\HWI. Une autre révision nécessite une nouvelle qualification du binaire et du schéma CSV. L’analyse peut fonctionner indépendamment du lanceur.

Le CSV permet de rejouer une panne de sonde ou une interruption de journalisation sans solliciter le matériel. [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) demanderait de qualifier une autre source de capteurs. Le lecteur dédié conserve le format natif et la distinction entre alarme, limitation et repos préventif. Les seuils expérimentaux sont issus de rendus sur portable. Une chauffe prolongée a aussi été observée pendant la vérification réseau. Surveiller jusqu’à la fin des transferts.

Tests depuis la racine avec python -B -m unittest -v. Valider ensuite sur un court CSV de la machine cible, puis simuler une interruption du journal avant tout essai supervisé. Le mode direct exige des mesures GPU positives et des alarmes SMART disponibles, même au repos.

### Qualification du démarrage guidé

Voir [le parcours guidé](skills/chillcompute/SKILL.md) pour lancer la réception avec -LogPath. La validation sur fichier alimenté en simulation couvre le lecteur et le lanceur. La saisie dans une fenêtre élevée, la journalisation automatique Pro et le mode adaptatif sous charge réelle restent à qualifier. Une suspension effective relève du contrôleur de la tâche. Toute modification du lecteur exige de vérifier à nouveau ses consommateurs et son empreinte avant emploi.

### Coordinateur Windows 1.1.0 · qualification locale du 23 décembre 2026

Sur MX550, la lecture [NVML](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) et le [contexte primaire CUDA](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__PRIMARY__CTX.html) maintenu sans activité ont laissé la carte retourner en D3 avant admission. Le premier essai a donc refusé le calcul. Les [événements CUDA](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__EVENT.html) horodatés pendant la qualification ont maintenu les mesures sans lancer de noyau. Voir les limites et la commande dans le skill. Ne pas généraliser à une autre carte sans nouvel essai.


### Coordination 1.2.0 · rejeu du 24 décembre 2026

Le [skill](skills/chillcompute/SKILL.md) détaille les exceptions légères, le compteur monotone sous verrou et les conditions de reprise. Le compteur séparé du moniteur couvre aussi les unités plus courtes que la cadence HWiNFO. Un enregistrement en cours après incident nécessite une vérification humaine. La surveillance reste coopérative, sans arrêt forcé. Le mode autonome reste inchangé.

## Reprise du coordinateur

Copier le skill complet, icônes incluses. Faire les essais dans une session de test
isolée, sans modifier la surveillance de production. Vérifier le lecteur et les chemins
de démarrage avant activation. Le dossier local donné à monitor --folder peut aussi
être fourni au tableau de bord par CHILLCOMPUTE_LOGS (chemin absolu du même dossier
de confiance, dans le processus du tableau de bord). Sans cette variable, le tableau
démarre sans historique et suit les nouvelles mesures partagées. Aucun journal, état
du compte, raccourci ou logiciel tiers n’est distribué.

Lancer python -B -m unittest discover -v dans le clone de test. Le rejeu historique
replay.py dépend de journaux privés non inclus. Ne pas lancer un second moniteur.
