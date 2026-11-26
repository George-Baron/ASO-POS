

def test_the_app_shell_is_served_for_client_routes_but_api_misses_stay_404(client, settings, tmp_path):
    (tmp_path / "index.html").write_text("<html>app</html>")
    settings.FRONTEND_DIST = tmp_path
    assert b"app" in b"".join(client.get("/till").streaming_content)
    assert client.get("/api/v1/nope/").status_code == 404
    assert client.post("/till").status_code in (404, 405)
