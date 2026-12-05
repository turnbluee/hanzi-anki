.PHONY: install validate test vendor build-starter studio clean clean-generated

install:
	python -m pip install -r requirements.txt
	npm install

validate:
	python src/build_course.py check examples/starter --strict

test:
	python -m pytest
	npm test

vendor:
	python src/bundle_vendor.py

build-starter:
	mkdir -p dist
	find dist -maxdepth 1 -type f -name '*.apkg' -delete
	python src/build_course.py build examples/starter --output-dir dist --strict

studio:
	python scripts/build_studio.py --output-dir site

clean-generated:
	find assets/generated -type f ! -name .gitkeep -delete
	find dist -maxdepth 1 -type f -name '*.apkg' -delete

clean: clean-generated
