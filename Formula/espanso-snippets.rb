class EspansoSnippets < Formula
  desc "Terminal-style editor for Espanso snippets"
  homepage "https://github.com/pokaneprishel/espanso-snippets"
  head "https://github.com/pokaneprishel/espanso-snippets.git", branch: "main"

  depends_on "python@3.12"

  def install
    libexec.install Dir["*"]
    system Formula["python@3.12"].opt_bin/"python3.12", "-m", "venv", libexec/".venv"
    system libexec/".venv/bin/pip", "install", "-r", libexec/"requirements.txt"
    (bin/"espanso-snippets").write <<~EOS
      #!/bin/bash
      exec "#{libexec}/.venv/bin/python" "#{libexec}/server.py" "$@"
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
