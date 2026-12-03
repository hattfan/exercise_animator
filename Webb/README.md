# Exercise Animator Webb (prototyp)

Starta från projektets rotmapp:

```powershell
python .\Webb\server.py
```

Servern lyssnar endast på `127.0.0.1:8765` och öppnar webbläsaren. Lägg till
spelare och köer, markera en spelare och dra en rörelse på planen. Tidslinjens
rörelse- och textblock går att flytta och längdjustera. Övningar kan sparas och
öppnas i Firestore när appen körs hostad.

**Rendera lokalt** använder projektets `template.blend`,
`apply_sketch_in_blender.py`, Blender-installation och `music.mp3`. Rendern
körs på datorn och hamnar i en timestampad mapp under `renders\`. Den snabba
förhandsvisningen är på som standard.

## Firebase Hosting

Den hostade versionen är en statisk Firebase Hosting-sajt på
`https://exercise-animator.web.app`. Firebase skapar en anonym session i
bakgrunden, så användaren behöver inte logga in. Firestore körs direkt i
webbläsaren; den hostade appen behöver ingen Python-server eller Cloud Run.
Sparade webbövningar använder `webDrawnExercises`. Firestore-reglerna tillåter
anonyma sessioner och befintliga verifierade Google-sessioner. Blender-rendering
finns bara när den lokala Python-servern körs.

Testa ändringar lokalt innan publicering. Deploya Hosting eller Firestore-regler
bara när användaren uttryckligen har godkänt produktionsdeploy i den aktuella
uppgiften:

```powershell
firebase deploy --only firestore:rules --project coacharn-5d339
firebase deploy --only hosting --project coacharn-5d339
```

## Kontrolldesign

Åtgärdsknappar i webbeditorn, inklusive spara, öppna, ångra, gör om och ta bort, ska följa samma
visuella stil som rörelseknapparna: ljus stil för sekundära knappar och mörkblå
markerad stil för primära knappar. Återanvänd `.movement-type` och
`.movement-type.active` i stället för att införa en separat knappdesign.

Textfält och väljare, som övningens namn och standardmål, ska använda samma
ljusa yta, kant, rundning och typografi som rörelseknapparna via
`.editor-field-control`.
