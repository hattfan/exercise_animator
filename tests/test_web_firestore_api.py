import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from tests.test_web_prototype import valid_exercise
from Webb import server


class WebFirestoreApiTests(unittest.TestCase):
    def setUp(self):
        self.http_server = ThreadingHTTPServer(("127.0.0.1", 0), server.WebbHandler)
        self.server_thread = threading.Thread(
            target=self.http_server.serve_forever,
            daemon=True,
        )
        self.server_thread.start()
        self.base_url = f"http://127.0.0.1:{self.http_server.server_address[1]}"

    def tearDown(self):
        self.http_server.shutdown()
        self.http_server.server_close()
        self.server_thread.join()

    def test_static_image_paths_serve_the_files_used_by_the_editor(self):
        for request_path, file_name in (
            ("/tom.png", "tom.png"),
            ("/Coachen_logo_green_black.png", "Coachen_logo_green_black.png"),
        ):
            with self.subTest(path=request_path):
                with urlopen(f"{self.base_url}{request_path}", timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(
                        response.read(),
                        (server.WEB_ROOT / file_name).read_bytes(),
                    )

    def test_save_list_and_load_use_web_drawn_collection(self):
        exercise = valid_exercise()
        with patch.object(server, "save_exercise", return_value="web-id") as save, \
             patch.object(
                 server,
                 "list_exercises",
                 return_value=[("web-id", exercise)],
             ), patch.object(server, "get_exercise", return_value=exercise):
            request = Request(
                f"{self.base_url}/api/web-exercises/save",
                data=json.dumps({"exercise": exercise}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=5) as response:
                saved = json.loads(response.read())
            with urlopen(f"{self.base_url}/api/web-exercises", timeout=5) as response:
                listed = json.loads(response.read())
            with urlopen(
                f"{self.base_url}/api/web-exercise?id=web-id",
                timeout=5,
            ) as response:
                loaded = json.loads(response.read())

        self.assertEqual(saved["id"], "web-id")
        self.assertEqual(listed["exercises"][0]["id"], "web-id")
        self.assertEqual(
            loaded["exercise"]["exercise_name"],
            exercise["exercise_name"],
        )
        self.assertEqual(
            save.call_args.kwargs["collection_name"],
            "webDrawnExercises",
        )

    def test_cloud_run_requires_a_google_bearer_token(self):
        with patch.dict(os.environ, {"K_SERVICE": "exercise-animator-api"}):
            with self.assertRaises(HTTPError) as response:
                urlopen(f"{self.base_url}/api/web-exercises", timeout=5)

        self.assertEqual(response.exception.code, 401)

    def test_cloud_run_rejects_non_google_firebase_sign_in(self):
        with patch.dict(os.environ, {"K_SERVICE": "exercise-animator-api"}):
            with patch.object(server, "get_firebase_app", return_value=(None, object())):
                with patch.object(
                    server.firebase_auth,
                    "verify_id_token",
                    return_value={
                        "email_verified": True,
                        "firebase": {"sign_in_provider": "password"},
                    },
                ):
                    request = Request(
                        f"{self.base_url}/api/web-exercises",
                        headers={"Authorization": "Bearer valid-token"},
                    )
                    with self.assertRaises(HTTPError) as response:
                        urlopen(request, timeout=5)

        self.assertEqual(response.exception.code, 403)

    def test_hosted_rendering_is_disabled_even_for_signed_in_users(self):
        exercise = valid_exercise()
        with patch.dict(os.environ, {"K_SERVICE": "exercise-animator-api"}):
            with patch.object(server, "get_firebase_app", return_value=(None, object())):
                with patch.object(
                    server.firebase_auth,
                    "verify_id_token",
                    return_value={
                        "email_verified": True,
                        "firebase": {"sign_in_provider": "google.com"},
                    },
                ):
                    request = Request(
                        f"{self.base_url}/api/render",
                        data=json.dumps({"exercise": exercise}).encode("utf-8"),
                        headers={
                            "Authorization": "Bearer valid-token",
                            "Content-Type": "application/json",
                        },
                        method="POST",
                    )
                    with self.assertRaises(HTTPError) as response:
                        urlopen(request, timeout=5)

        self.assertEqual(response.exception.code, 503)


if __name__ == "__main__":
    unittest.main()
