(function (root) {
  const COLLECTION_NAME = "webDrawnExercises";

  function getCollection(firestore) {
    if (!firestore || typeof firestore.collection !== "function") {
      throw new Error("Firestore kunde inte starta.");
    }
    return firestore.collection(COLLECTION_NAME);
  }

  async function save(firestore, exercise) {
    const exerciseName = exercise.exercise_name.trim();
    const matches = await getCollection(firestore)
      .where("exercise_name", "==", exerciseName)
      .limit(2)
      .get();
    if (matches.docs.length > 1) {
      throw new Error(
        `Flera Firestore-övningar heter "${exerciseName}". Byt namn på en innan du sparar.`,
      );
    }

    const document = matches.docs.length
      ? matches.docs[0].ref
      : getCollection(firestore).doc();
    const data = JSON.parse(JSON.stringify(exercise));
    data.exercise_name = exerciseName;
    data.firestore_exercise_id = document.id;
    await document.set(data, { merge: true });
    return { id: document.id, name: exerciseName };
  }

  async function list(firestore) {
    const snapshot = await getCollection(firestore).get();
    return snapshot.docs
      .map((document) => {
        const exercise = document.data();
        if (!exercise || exercise.format !== "floorball-exercise") return null;
        return {
          id: document.id,
          name: exercise.exercise_name || "Namnlös övning",
        };
      })
      .filter(Boolean)
      .sort((first, second) => (
        first.name.localeCompare(second.name, "sv")
        || first.id.localeCompare(second.id)
      ));
  }

  async function get(firestore, documentId) {
    if (
      typeof documentId !== "string"
      || !documentId.trim()
      || documentId.includes("/")
      || documentId.includes("\\")
    ) {
      throw new Error("Välj en sparad övning.");
    }
    const document = await getCollection(firestore).doc(documentId).get();
    const exercise = document.exists ? document.data() : null;
    if (!exercise || exercise.format !== "floorball-exercise") {
      throw new Error("Övningen hittades inte i Firestore.");
    }
    return { ...exercise, firestore_exercise_id: documentId };
  }

  const storage = { get, list, save };
  if (typeof module !== "undefined" && module.exports) module.exports = storage;
  if (root) root.exerciseFirestoreStorage = storage;
})(typeof window === "undefined" ? globalThis : window);
