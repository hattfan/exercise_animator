const assert = require("node:assert/strict");
const test = require("node:test");

const storage = require("../Webb/firestore-storage.js");

function createFirestore(initialDocuments = []) {
  const documents = new Map(
    initialDocuments.map(([id, data]) => [id, { ...data }]),
  );
  let nextId = 0;
  const collection = {
    where(field, operator, value) {
      assert.equal(field, "exercise_name");
      assert.equal(operator, "==");
      return {
        limit(count) {
          assert.equal(count, 2);
          return {
            async get() {
              const docs = [...documents.entries()]
                .filter(([, data]) => data[field] === value)
                .map(([id]) => ({ ref: makeReference(id) }));
              return { docs };
            },
          };
        },
      };
    },
    doc(id) {
      return makeReference(id || `new-${++nextId}`);
    },
    async get() {
      return {
        docs: [...documents.entries()].map(([id]) => ({
          id,
          data: () => ({ ...documents.get(id) }),
        })),
      };
    },
  };
  function makeReference(id) {
    return {
      id,
      async set(data, options) {
        documents.set(id, options.merge
          ? { ...documents.get(id), ...data }
          : { ...data });
      },
      async get() {
        return {
          exists: documents.has(id),
          data: () => ({ ...documents.get(id) }),
        };
      },
    };
  }
  return {
    collection(name) {
      assert.equal(name, "webDrawnExercises");
      return collection;
    },
  };
}

test("save reuses the named document and writes its document ID", async () => {
  const firestore = createFirestore([
    ["existing", { exercise_name: "Träning", retained: true }],
  ]);
  const result = await storage.save(firestore, {
    exercise_name: " Träning ",
    format: "floorball-exercise",
  });

  assert.deepEqual(result, { id: "existing", name: "Träning" });
  assert.deepEqual(
    await storage.get(firestore, "existing"),
    {
      exercise_name: "Träning",
      format: "floorball-exercise",
      firestore_exercise_id: "existing",
      retained: true,
    },
  );
});

test("save creates a new document when no matching name exists", async () => {
  const firestore = createFirestore();
  const result = await storage.save(firestore, {
    exercise_name: "Ny övning",
    format: "floorball-exercise",
  });

  assert.deepEqual(result, { id: "new-1", name: "Ny övning" });
  assert.equal((await storage.get(firestore, result.id)).exercise_name, "Ny övning");
});

test("save rejects duplicate names", async () => {
  const firestore = createFirestore([
    ["first", { exercise_name: "Dublett" }],
    ["second", { exercise_name: "Dublett" }],
  ]);

  await assert.rejects(
    storage.save(firestore, {
      exercise_name: "Dublett",
      format: "floorball-exercise",
    }),
    /Flera Firestore-övningar/,
  );
});

test("list filters invalid documents and sorts by Swedish name", async () => {
  const firestore = createFirestore([
    ["z", { format: "floorball-exercise", exercise_name: "Övning" }],
    ["invalid", { exercise_name: "Ska inte visas" }],
    ["a", { format: "floorball-exercise", exercise_name: "Äpple" }],
  ]);

  assert.deepEqual(await storage.list(firestore), [
    { id: "a", name: "Äpple" },
    { id: "z", name: "Övning" },
  ]);
});

test("get rejects invalid IDs and missing exercises", async () => {
  const firestore = createFirestore();
  await assert.rejects(storage.get(firestore, "../invalid"), /Välj en sparad övning/);
  await assert.rejects(storage.get(firestore, "missing"), /hittades inte i Firestore/);
});
