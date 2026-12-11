# Proposed GitHub publication ? NOT EXECUTED

The public repository URL remains unchanged. The commands below first preserve the current simplified public main as reference-implementation and v1-reference, then replace main with this fresh-history release and add v1.1-revision. Run only after explicit approval. No remote, branch-preservation operation, tag or push in this plan has been executed.

```powershell
Set-Location E:\GraphSE-Learn-release
$publicUrl = 'https://github.com/bushra-aljohani/GraphSE-Learn-Design-and-Evaluation-of-an-Evidence-Grounded-Agentic-GraphRAG-System-for-SE.git'
git -c safe.directory=E:/GraphSE-Learn-release remote add origin $publicUrl
if ($LASTEXITCODE -ne 0) { throw 'Check existing remote configuration before continuing' }
git -c safe.directory=E:/GraphSE-Learn-release fetch origin main
if ($LASTEXITCODE -ne 0) { throw 'Fetch failed' }
$referenceCommit = git -c safe.directory=E:/GraphSE-Learn-release rev-parse refs/remotes/origin/main
$releaseCommit = git -c safe.directory=E:/GraphSE-Learn-release rev-parse HEAD
git -c safe.directory=E:/GraphSE-Learn-release show --no-patch --format=fuller $referenceCommit
$existingDestinations = @(git -c safe.directory=E:/GraphSE-Learn-release ls-remote origin refs/heads/reference-implementation refs/tags/v1-reference refs/tags/v1.1-revision)
if ($LASTEXITCODE -ne 0) { throw 'Remote inspection failed' }
if ($existingDestinations.Count -gt 0) { throw 'A destination already exists; inspect it before continuing' }
# Confirm the fetched commit is the simplified version to preserve.
git -c safe.directory=E:/GraphSE-Learn-release branch reference-implementation $referenceCommit
git -c safe.directory=E:/GraphSE-Learn-release tag v1-reference $referenceCommit
git -c safe.directory=E:/GraphSE-Learn-release push --atomic origin refs/heads/reference-implementation:refs/heads/reference-implementation refs/tags/v1-reference:refs/tags/v1-reference
if ($LASTEXITCODE -ne 0) { throw 'Reference preservation failed; do not replace main' }
git -c safe.directory=E:/GraphSE-Learn-release tag v1.1-revision $releaseCommit
git -c safe.directory=E:/GraphSE-Learn-release push --atomic "--force-with-lease=refs/heads/main:$referenceCommit" origin HEAD:refs/heads/main refs/tags/v1.1-revision:refs/tags/v1.1-revision
if ($LASTEXITCODE -ne 0) { throw 'Main update rejected; inspect remote changes' }
git -c safe.directory=E:/GraphSE-Learn-release ls-remote origin refs/heads/main refs/heads/reference-implementation refs/tags/v1-reference refs/tags/v1.1-revision
```

The lease refuses to overwrite a main branch changed after fetch. No force is used on the reference branch or tags. Abort on any existing destination rather than deleting or replacing it. The README URL and the URL in the manuscript stay the same. Do not upload _build or restored licensed text.
