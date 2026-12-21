#!/bin/bash

new_ver=$1

echo "next version: $new_ver"

read -p "Are you sure? " -n 1 -r
echo    # (optional) move to a new line
if [[ $REPLY =~ ^[Yy]$ ]]
then
    # do dangerous stuff

	echo "Updating Changelog"

	towncrier build --version "$new_ver"
	git diff --staged
	read -p "Are you sure? " -n 1 -r
	echo    # (optional) move to a new line
	if [[ $REPLY =~ ^[Yy]$ ]]
	then
		git add doc/source/changelog.rst

		echo "Updating changelog to next version: " > commit_template

		git commit -t commit_template && rm commit_template && 	echo "Tagging next release" && 	git tag "v$new_ver" && 	git push --tags && git push
	fi
fi

