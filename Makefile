.PHONY: run install uninstall brew-head

run:
	./run.sh

install:
	./install.sh

uninstall:
	./uninstall.sh

brew-head:
	brew install --HEAD ./Formula/espanso-snippets.rb
