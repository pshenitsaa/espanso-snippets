class EspansoSnippets < Formula
  desc "Editor for Espanso snippets"
  homepage "https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph"
  head "https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph.git", branch: "main"

  depends_on "python@3.12"

  def install
    libexec.install Dir["*"]
    system Formula["python@3.12"].opt_bin/"python3.12", "-m", "venv", libexec/".venv"
    system libexec/".venv/bin/pip", "install", "-r", libexec/"requirements.txt"
    (bin/"espanso-snippets").write <<~EOS
      #!/bin/bash
      set -euo pipefail
      PY="#{libexec}/.venv/bin/python"
      SRV="#{libexec}/server.py"
      PORT=17865
      ACTION="focus"
      if [[ "\${1:-}" == "--quick" ]]; then ACTION="quick"; fi
      URL="http://127.0.0.1:\${PORT}/api/window/\${ACTION}"
      if "\$PY" -c "import urllib.request; urllib.request.urlopen(urllib.request.Request('\$URL', data=b'{}', method='POST'), timeout=0.6)" >/dev/null 2>&1; then
        exit 0
      fi
      exec "\$PY" "\$SRV" --port "\$PORT" "\$@"
    EOS
  end

  def caveats
    <<~EOS
      Start the editor with:
        espanso-snippets

      Espanso itself must already be installed.
    EOS
  end

  test do
    assert_predicate bin/"espanso-snippets", :exist?
  end
end
