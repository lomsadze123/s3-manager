# s3-manager

A small command-line tool for working with Amazon S3 and other S3-compatible storage (MinIO, LocalStack, ...).

I built this project as an assignment for my master's DevOps course. The goal was to practice
Python project setup with Poetry, configuration with environment variables, logging, and working
with AWS S3 through boto3. I tried to keep the code simple and readable rather than "enterprise-grade".

## Features

- **Buckets:** list, create (in any region with `--region`, with versioning turned on right away
  with `-vers`), check if a bucket exists, create only if missing (`ensure`), and delete only if it
  exists (with confirmation)
- **List objects:** show every object in a bucket (or one folder) with its size and date (`object list`)
- **Uploads:** upload a local file, or download a file from a URL and upload it to S3
- **Small and large files:** small files are sent in one `put_object` request, large files with a
  multipart upload (part by part, aborted cleanly on failure). Chosen automatically by file size
  (default: from 100 MiB) or forced with `--method small|large`. boto3's managed transfers are
  available too: `--method upload_file|upload_fileobj`
- **File type validation:** URL downloads (always) and local uploads (with `--validate-mime`) are
  checked with python-magic, only `.bmp`, `.jpg`, `.jpeg`, `.png`, `.webp` and `.mp4` are accepted
- **Upload into a folder by type:** `object upload FILE BUCKET -bt` (`--by-type`) uploads a file of
  any extension into a folder named after its real type, detected from the content with
  python-magic (`photo.jpg` → `jpg/photo.jpg`, `report.pdf` → `pdf/report.pdf`, a `fake.jpg` that
  is really a PNG → `png/fake.jpg`). When magic only sees plain text or raw bytes, the file's own
  extension decides (`data.csv` → `csv/data.csv`); with no type and no extension it goes to `unknown/`
- **Default encryption:** show a bucket's default encryption or set it to SSE-S3 / AES256
  (`bucket encryption NAME -es --enable`)
- **Lifecycle policy:** delete objects automatically 120 days (or any number of days) after
  creation, for the whole bucket or one folder
- **Bucket policies:** generate a public-read policy (whole bucket or only some folders), apply it,
  read the current policy, and apply one only if the bucket has none (`policy ensure`). The lecture's
  "multiple" policy (list versions, read, change ACLs, delete) can be applied to test buckets
  (`policy create-multiple`)
- **Public access:** turn off *Block Public Access* and make a bucket publicly readable in one command
- **Object ACLs:** make a single object `public-read` or `private`
- **Delete a file:** pass the bucket, the key and the `-del` flag (`object file BUCKET KEY -del`) to
  delete one object; without the flag the command only shows its size and type
- **Versioning:** check whether a bucket has versioning enabled (`bucket versioning NAME -vs`),
  turn it on or suspend it, list the versions of a file with their creation dates
  (`object file BUCKET KEY -ver`), and upload the second-to-last version (`-rp`) or any chosen
  version (`-rbt VERSION_ID`) again as a new version
- **Delete old versions:** pass a bucket and one or more files
  (`object old-versions BUCKET KEY [KEY...]`) to list the versions of each file and permanently
  delete every version created more than 6 months ago (`--months N`). The latest version is always
  kept, `--dry-run` only shows what would be deleted
- **Organize by extension:** pass the bucket and the `-ext` flag (`bucket organize NAME -ext`) to
  move every file into a folder named after its extension (`image.jpg` → `jpg/image.jpg`,
  `demo.csv` → `csv/demo.csv`) and print how many files were moved per extension (`csv - 2`).
  With `--unknown`, files without an extension go to `unknown/`
- **Static website hosting:** `host deploy BUCKET PATH` turns a bucket into a public website in one
  step (create the bucket if needed, public-read policy, website hosting, upload) and prints the URL.
  It works for a single `index.html` and for a built React app (`--spa`). Every file gets the right
  `Content-Type` and `Cache-Control`. `host config`, `host upload` and `host status` do the single steps.
  My own extra arguments: `--error-document error.html` (custom 404 page), `--open` (open the site in
  the browser) and `host delete [--purge]` (take the site down, optionally deleting its files)
- **One-command hosting of a downloaded website:** `python main.py host BUCKET --source FOLDER`
  uploads a project folder (here the [do-community/html_demo_site](https://github.com/do-community/html_demo_site)
  source in `static_web_page/html_demo_site/`), sets the `WebsiteConfiguration`, makes the bucket
  publicly readable and prints the website URL. It is a shortcut for `host deploy`
- **Object detection with AWS Lambda:** `detect deploy BUCKET` creates a Lambda function and connects
  it to the bucket, so every new `.jpg` / `.jpeg` / `.png` is sent to the free
  [API Ninjas Object Detection](https://api-ninjas.com/api/objectdetection) API (or Hugging Face) and
  the result is saved next to the image as JSON (`cat.jpg` → `cat.json`). `detect image` uploads an
  image and prints the detected objects (`--output photo.json` also saves the model's answer
  locally), `detect local` calls the API without AWS, `detect delete` removes everything again
- **Organize by extension with AWS Lambda:** `organize deploy BUCKET` creates a second Lambda
  function (role `LabRole`) that runs for every new file in the bucket and moves it into a folder
  named after its extension (`demo.csv` → `csv/demo.csv`), so files are sorted the moment they are
  uploaded. It is the automatic version of `bucket organize -ext`. `organize delete` removes it
- **Image analysis with AWS Lambda and four API Ninjas endpoints:** `analyze deploy BUCKET` creates
  a third Lambda function (the lecture's `lambda_1.py` with Hugging Face replaced by API Ninjas) that
  runs on `s3:ObjectCreated:*` for every new image. It reads the image from S3 as bytes, sends it to
  image classification, object detection, celebrity and text recognition (OCR), and saves each JSON
  answer separately as `json/{api_type}_{image_name}.json` (`sample.jpg` →
  `json/classification_sample.json`, `json/objectdetection_sample.json`, `json/celebrity_sample.json`,
  `json/ocr_sample.json`). `--apis` picks the endpoints, `--result-bucket` saves into a designated
  bucket. `analyze image` uploads an image and prints a summary of each answer (`--output-dir`
  saves the JSON files locally), `analyze local` calls the APIs without AWS, `analyze delete`
  removes it (see [Image analysis with AWS Lambda](#image-analysis-with-aws-lambda))
- **Running the lecture's Lambda from the AWS console:** step-by-step instructions and sample test
  events in `aws_lambda/events/` (see [Running a Lambda function from the AWS console](#running-a-lambda-function-from-the-aws-console))
- **Server-less form with API Gateway and DynamoDB (Lecture 6, Project 1):** `serverless/project_1_form/`
  is a [Serverless Framework](https://www.serverless.com/framework/docs) project. One command
  (`npm run deploy:form`) creates the Lambda functions, the REST API `SubmitFormAPI` (stage `prod`,
  `GET /` shows the form, `POST /` saves it, CORS on) and the DynamoDB table `serverlessFORM-prod`.
  In the lecture the table and the API were created by hand in the console, and the API URL had to be
  pasted into `form.js` (see [Server-less form](#server-less-form-lecture-6-project-1))
- **Image and video analysis with AWS Rekognition (Lecture 6, Project 2):**
  `serverless/project_2_rekognition/` (`npm run deploy:rekognition`) creates a bucket where every new
  `.jpeg` / `.jpg` / `.png` is labelled by Rekognition `DetectLabels`, and every `.mp4` starts a video
  label job. When the job is done, Rekognition notifies SNS, which runs a second Lambda function. Both
  save the labels in the DynamoDB table `rekognitionAnalyzeDB-dev` (see
  [Image and video analysis with Rekognition](#image-and-video-analysis-with-rekognition-lecture-6-project-2))
- **Hugging Face image upload (Lecture 8):** `serverless/project_3_hf_upload/` (`npm run deploy:hf`)
  is an HTML / CSS / JS page where you pick an image and a Hugging Face model. Submit sends it through
  API Gateway (`HuggingFaceUploadAPI`) to a Lambda function that saves the image to a private S3
  bucket, sends it to the Hugging Face Inference API (or to API Ninjas object detection when the
  free Hugging Face credits are used up) and saves the model's answer in the DynamoDB table
  `hfImageResults-prod` (see [Hugging Face image upload](#hugging-face-image-upload-lecture-8))
- **myauto.ge photos → S3 → Rekognition → DynamoDB (Lecture 8, optional):** `myauto_manager.py` is
  an argparse script that downloads car photos from [myauto.ge](https://www.myauto.ge) (filters:
  manufacturer, year, price, number of pages / cars / photos) into one folder per car and uploads
  the folder **recursively** to S3. `serverless/project_4_myauto_rekognition/` (`npm run deploy:myauto`)
  creates the bucket, a Lambda function that sends every uploaded photo to Rekognition
  `DetectLabels` + `DetectText` (license plates, badges) and the DynamoDB table `rekognitionAnalysesDB`.
  `results` prints what Rekognition found; a draw.io diagram is in the project folder (see
  [myauto.ge photos → Rekognition](#myautoge-photos--rekognition-lecture-8-optional))
- **Inspirational quotes:** `quote --inspire` prints a random quote from the
  [Quotable API](https://api.quotable.kurokeita.dev/), `quote --inspire "Nelson Mandela"` a quote by
  that author, and `quote BUCKET --inspire "Nelson Mandela" --save` also saves the quote as a `.json`
  object in the bucket (`quotes/nelson-mandela/<id>.json`)
- **Configuration** through a `.env` file (credentials are never stored in the code)
- **VPC infrastructure (argparse script):** `python vpc_manager.py create --vpc-name my-vpc
  --public-subnets N --private-subnets M` creates a VPC with a Name tag, an Internet Gateway, N
  public and M private subnets (at most 200 together, the AWS default limit) with CIDR blocks
  calculated by `ipaddress` and spread over the Availability Zones, one shared route table per
  kind (`0.0.0.0/0` → Internet Gateway only in the public one) and an optional NAT gateway
  (`--nat`). `--dry-run` shows the plan, `list` shows what exists, and `destroy` finds everything by
  name and deletes it in the order AWS requires (see
  [VPC infrastructure with argparse](#vpc-infrastructure-with-argparse))
- **EC2 instance (argparse script):** `python ec2_manager.py launch --name web1 --vpc-id vpc-...
  --subnet-id subnet-...` checks both IDs with AWS, finds the newest official Amazon Linux 2023
  AMI, creates a key pair (`web1-key.pem`, permissions `0400`) and a security group that allows SSH
  only from your external IP (or `--custom-ssh-ip`), launches the instance, waits until it runs and
  connects to port 22 with `socket`. AWS errors are shown as one readable line with a hint, and
  `terminate` removes everything again (see [EC2 instance with argparse](#ec2-instance-with-argparse))
- **Logging** of every operation, with a `--verbose` mode for debugging
- **Readable errors** instead of Python tracebacks (e.g. `ERROR: The bucket does not exist. (NoSuchBucket)`)
- Works with any S3-compatible service through an optional endpoint URL

## Technologies

| Tool | Used for |
|---|---|
| Python 3.11+ | language |
| [Poetry](https://python-poetry.org/) | dependency management, virtual environment, packaging |
| [boto3](https://boto3.amazonaws.com/v1/documentation/api/latest/index.html) | AWS SDK for Python, talks to the S3 API |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | loads configuration from a `.env` file |
| [Typer](https://typer.tiangolo.com/) | builds the CLI from Python functions and type hints |
| [requests](https://requests.readthedocs.io/) | downloads files from URLs |
| [python-magic](https://github.com/ahupp/python-magic) | detects the real file type of downloads and `--by-type` uploads (wrapper around the `libmagic` C library) |
| `logging` (standard library) | operation logs |
| [AWS Lambda](https://docs.aws.amazon.com/lambda/) + [urllib3](https://urllib3.readthedocs.io/) | the object detection function (`aws_lambda/object_detection.py`), the organize-by-extension function (`aws_lambda/organize_by_extension.py`) and the image analysis function (`aws_lambda/image_analysis.py`); urllib3 is already in the Lambda runtime, so no layer is needed |
| [API Ninjas Object Detection](https://api-ninjas.com/api/objectdetection) | free object detection API (no bank card); Hugging Face `facebook/detr-resnet-50` as an option |
| API Ninjas [Object Detection](https://api-ninjas.com/api/objectdetection), [Image to Text](https://api-ninjas.com/api/imagetotext), [Celebrity](https://api-ninjas.com/api/celebrity), Image Classification (`/v1/imageclassification`) | the four endpoints of the image analysis function (`analyze`), same free key |
| `concurrent.futures` (standard library) | the image analysis function calls the four endpoints in parallel |
| [pytest](https://docs.pytest.org/) | unit tests |
| [Node.js](https://nodejs.org/) + [Vite](https://vite.dev/) + [React](https://react.dev/) | only for building the React demo site in `static_web_page/react-app/` |
| [Serverless Framework v3](https://www.serverless.com/framework/docs) (npm package `serverless`) | deploys the Lecture 6 projects in `serverless/` from a `serverless.yml` (CloudFormation under the hood). v3 like in the lecture: v4 needs a Serverless account login |
| [Amazon API Gateway](https://docs.aws.amazon.com/apigateway/) + [DynamoDB](https://docs.aws.amazon.com/dynamodb/) | Project 1: the REST API in front of the form's Lambda functions, and the table for the submitted forms |
| [Amazon Rekognition](https://docs.aws.amazon.com/rekognition/) + [SNS](https://docs.aws.amazon.com/sns/) | Project 2: labels for images and videos; SNS tells the second Lambda function that a video job is done |

## Installation

You need Python 3.11+, Poetry, and the `libmagic` system library (used by python-magic):

```bash
brew install libmagic          # macOS
sudo apt install libmagic1     # Debian / Ubuntu
```

Then:

```bash
git clone https://github.com/lomsadze123/s3-manager.git
cd s3-manager
poetry install
```

`poetry install` creates a virtual environment and installs the exact dependency versions from
`poetry.lock`, plus the project itself, so the `s3-manager` command becomes available:

```bash
poetry run s3-manager --help
```

The Lecture 6 projects in `serverless/` are deployed with the Serverless Framework, which needs
[Node.js](https://nodejs.org/) 18 or newer, and AWS credentials in `~/.aws/credentials`:

```bash
cd serverless && npm install      # Serverless Framework v3 into serverless/node_modules
```

## Environment variables

Copy the example file and fill in your values:

```bash
cp .env.example .env
```

| Variable | Required | Description |
|---|---|---|
| `AWS_ACCESS_KEY_ID` | yes* | Access key of an IAM user |
| `AWS_SECRET_ACCESS_KEY` | yes* | Secret key of the same IAM user |
| `AWS_SESSION_TOKEN` | no | Only for temporary credentials (e.g. AWS Academy / Learner Lab). Leave empty for IAM user keys. |
| `AWS_REGION` | no | Region for new buckets, e.g. `eu-central-1` (default: `us-east-1`) |
| `S3_ENDPOINT_URL` | no | Endpoint of an S3-compatible service, e.g. `http://localhost:9000` for MinIO. Leave empty for AWS. |
| `API_NINJAS_KEY` | for `detect` and `analyze` | Key from [api-ninjas.com](https://api-ninjas.com) (free, no bank card). `detect deploy` / `analyze deploy` copy it into the Lambda function's environment variables. The Lecture 8 upload project reads its own copy from `serverless/project_3_hf_upload/.env` |
| `HF_API_TOKEN` | no | Hugging Face token, only for `detect ... --provider huggingface`. The Lecture 8 upload project reads its own copy from `serverless/project_3_hf_upload/.env` |
| `LAMBDA_ROLE_ARN` | no | IAM role of the Lambda function. Empty: the account's `LabRole` (AWS Academy), or pass `--role-arn` |
| `MYAUTO_BUCKET` | no | Default `--bucket` for `myauto_manager.py upload` / `run` (the `MyAutoBucketName` output of `npm run deploy:myauto`) |

\* If the keys are not set, boto3 falls back to its normal credential lookup (for example
`~/.aws/credentials` created by `aws configure`).

Variables that are already set in the shell take priority over `.env`, so you can override a value
for one command: `AWS_REGION=eu-west-1 poetry run s3-manager bucket list`.

**Getting credentials:** in the AWS console, create an IAM user (not your root account), attach the
`AmazonS3FullAccess` policy, and create an access key for it under *Security credentials*.

> The `.env` file contains secrets and is listed in `.gitignore`. Only `.env.example` (without values)
> is committed.

## Usage examples

A full walkthrough, from creating a bucket to making a file public:

```bash
# 1. create a bucket (names are global, so pick a unique one)
poetry run s3-manager bucket create my-unique-bucket-2026 --enable-acl
poetry run s3-manager bucket exists my-unique-bucket-2026
poetry run s3-manager bucket ensure my-unique-bucket-2026   # already exists -> nothing happens

# 2. upload a local file and files from the internet
poetry run s3-manager object upload ./photo.jpg my-unique-bucket-2026
poetry run s3-manager object upload ./photo.jpg my-unique-bucket-2026 --key dev/photo.jpg --validate-mime
poetry run s3-manager object upload ./video.mp4 my-unique-bucket-2026   # >= 100 MiB -> multipart
poetry run s3-manager object upload ./backup.zip my-unique-bucket-2026 --method large --part-size-mb 50
poetry run s3-manager object upload-url https://www.python.org/static/img/python-logo.png my-unique-bucket-2026
poetry run s3-manager object upload-url https://picsum.photos/400 my-unique-bucket-2026 --key test/random
#   -> no extension in the key, so it is saved as test/random.jpg
poetry run s3-manager object upload ./report.pdf my-unique-bucket-2026 --by-type   # -> pdf/report.pdf
poetry run s3-manager object upload ./fake.jpg my-unique-bucket-2026 -bt           # real PNG -> png/fake.jpg

# 3. make only the dev/ and test/ folders public (skipped if the bucket already has a policy)
poetry run s3-manager policy generate-public-read my-unique-bucket-2026 --prefix dev --prefix test  # preview
poetry run s3-manager policy ensure my-unique-bucket-2026
poetry run s3-manager policy get my-unique-bucket-2026

# the file is now available at:
# https://my-unique-bucket-2026.s3.<region>.amazonaws.com/dev/photo.jpg

# 4. delete every object automatically 120 days after it was uploaded
poetry run s3-manager lifecycle set my-unique-bucket-2026
poetry run s3-manager lifecycle get my-unique-bucket-2026

# 5. look at one file, then delete it with the -del flag
poetry run s3-manager object file my-unique-bucket-2026 dev/photo.jpg
poetry run s3-manager object file my-unique-bucket-2026 dev/photo.jpg -del

# 6. versioning: turn it on, upload the same key twice, list the versions, bring back the old one
poetry run s3-manager bucket versioning my-unique-bucket-2026 -vs              # never enabled
poetry run s3-manager bucket versioning my-unique-bucket-2026 --enable -vs
poetry run s3-manager object upload ./photo.jpg my-unique-bucket-2026 --key notes/photo.jpg
poetry run s3-manager object upload ./other.jpg my-unique-bucket-2026 --key notes/photo.jpg
poetry run s3-manager object file my-unique-bucket-2026 notes/photo.jpg -ver   # 2 versions
poetry run s3-manager object file my-unique-bucket-2026 notes/photo.jpg -rp    # photo.jpg is the latest again
poetry run s3-manager object file my-unique-bucket-2026 notes/photo.jpg -ver   # 3 versions
# delete versions older than 6 months of one or more files (the latest version is always kept)
poetry run s3-manager object old-versions my-unique-bucket-2026 notes/photo.jpg demo.csv --dry-run
poetry run s3-manager object old-versions my-unique-bucket-2026 notes/photo.jpg demo.csv   # asks first
# fresh test versions are never 6 months old; --months 0 treats every non-latest version as old
poetry run s3-manager object old-versions my-unique-bucket-2026 notes/photo.jpg --months 0 --dry-run

# 7. sort the files in the bucket root into folders by extension
poetry run s3-manager object upload ./image.jpg my-unique-bucket-2026
poetry run s3-manager object upload ./demo.csv my-unique-bucket-2026
poetry run s3-manager object upload ./users.csv my-unique-bucket-2026
poetry run s3-manager bucket organize my-unique-bucket-2026 -ext   # csv - 2, jpg - 1
poetry run s3-manager bucket organize my-unique-bucket-2026 -ext   # nothing left to move

# 8. extras from the Catch UP 2 lecture script
poetry run s3-manager bucket create my-versioned-bucket-2026 --region us-west-2 -vers   # other region + versioning
poetry run s3-manager bucket encryption my-unique-bucket-2026 --enable -es             # AES256 by default
poetry run s3-manager object list my-unique-bucket-2026                               # every key, size, date
poetry run s3-manager object list my-unique-bucket-2026 --prefix csv/
poetry run s3-manager object upload ./demo.csv my-unique-bucket-2026 --method upload_file
poetry run s3-manager object upload ./demo.csv my-unique-bucket-2026 --method upload_fileobj
poetry run s3-manager object file my-unique-bucket-2026 notes/photo.jpg -ver               # copy an id
poetry run s3-manager object file my-unique-bucket-2026 notes/photo.jpg -rbt <VERSION_ID>  # bring it back
poetry run s3-manager bucket organize my-unique-bucket-2026 -ext --unknown   # README -> unknown/README
poetry run s3-manager policy create-multiple my-unique-bucket-2026          # asks first: anyone can delete!

# 9. host a static website (see "Static website hosting" below)
poetry run s3-manager host deploy beka-site-2026 static_web_page/index.html   # page with my name
cd static_web_page/react-app && npm install && npm run build && cd ../..       # React -> dist/
poetry run s3-manager host deploy beka-react-2026 static_web_page/react-app/dist --spa
poetry run s3-manager host status beka-react-2026
poetry run s3-manager host config beka-react-2026 --disable                    # website off again
# my own arguments: custom 404 page, open the browser, take the site down
poetry run s3-manager host deploy beka-site-2026 static_web_page/index.html --error-document error.html --open
#   -> http://beka-site-2026.s3-website-us-east-1.amazonaws.com/missing shows static_web_page/error.html
poetry run s3-manager host status beka-site-2026 --open
poetry run s3-manager host delete beka-site-2026            # hosting off, files stay
poetry run s3-manager host delete beka-site-2026 --purge    # hosting off and every file deleted
# a downloaded website (github.com/do-community/html_demo_site) with ONE command, as a script:
poetry run python main.py host beka-demo-site-2026 --source static_web_page/html_demo_site
poetry run python main.py host delete beka-demo-site-2026 --purge -y   # clean up

# 10. object detection with Lambda (see "Object detection with AWS Lambda" below)
poetry run s3-manager detect local ./photo.jpg                # test the API key, no AWS
poetry run s3-manager bucket create beka-detect-2026
poetry run s3-manager detect deploy beka-detect-2026          # function + permission + trigger
poetry run s3-manager detect image beka-detect-2026 ./photo.jpg   # upload, wait for photo.json, print it
poetry run s3-manager object list beka-detect-2026            # photo.jpg and photo.json
poetry run s3-manager detect image beka-detect-2026 ./photo.jpg --output photo.json
#   -> photo.jpg + photo.json are the image and the ML model's answer (the assignment submission)
poetry run s3-manager detect delete beka-detect-2026          # trigger + function removed

# 10b. organize new files by extension with Lambda (a different bucket than detection!)
poetry run s3-manager bucket create beka-organize-2026
poetry run s3-manager organize deploy beka-organize-2026      # function + permission + trigger
poetry run s3-manager object upload ./demo.csv beka-organize-2026
poetry run s3-manager object list beka-organize-2026          # a few seconds later: csv/demo.csv
poetry run s3-manager organize delete beka-organize-2026      # trigger + function removed

# 10c. image analysis with Lambda: 4 API Ninjas endpoints (a different bucket again!)
poetry run s3-manager analyze local ./sample.jpg              # test the key and the 4 endpoints, no AWS
poetry run s3-manager bucket create beka-analyze-2026
poetry run s3-manager analyze deploy beka-analyze-2026        # function + permission + trigger
poetry run s3-manager analyze image beka-analyze-2026 ./sample.jpg --output-dir results
#   -> s3://beka-analyze-2026/json/classification_sample.json, objectdetection_sample.json,
#      celebrity_sample.json, ocr_sample.json (and the same files in results/json/)
poetry run s3-manager object list beka-analyze-2026 --prefix json/
poetry run s3-manager analyze image beka-analyze-2026 ./michael_jordan.jpg   # celebrity: name from the file name
poetry run s3-manager analyze deploy beka-analyze-2026 --apis objectdetection,ocr --result-bucket beka-results-2026
poetry run s3-manager analyze delete beka-analyze-2026        # trigger + function removed

# 11. inspirational quotes (see "Inspirational quotes" below)
poetry run s3-manager quote --inspire                         # random quote, no AWS needed
poetry run s3-manager quote --inspire "Nelson Mandela"        # quote by one author
poetry run s3-manager quote my-unique-bucket-2026 --inspire "Nelson Mandela" --save
#   -> saved to s3://my-unique-bucket-2026/quotes/nelson-mandela/<id>.json
poetry run s3-manager quote my-unique-bucket-2026 --inspire --save --key quotes/today.json

# 12. Lecture 6: server-less form and Rekognition (Node.js + Serverless Framework v3, see below)
cd serverless && npm install                                  # once
npm run deploy:form                                           # Lambda + API Gateway + DynamoDB table
#   -> endpoints:
#        POST - https://abc123.execute-api.us-east-1.amazonaws.com/prod/
#        GET - https://abc123.execute-api.us-east-1.amazonaws.com/prod/    <- open it, fill in the form
npm run deploy:rekognition                                    # bucket + 2 Lambdas + SNS topic + DynamoDB
cd .. && poetry run s3-manager object upload ./photo.jpg rekognition-media-<account-id>-dev
#   -> a few seconds later the labels are in the DynamoDB table rekognitionAnalyzeDB-dev
cd serverless && npm run remove:form                          # deletes the API, functions and table

# 12b. Lecture 8: image + Hugging Face model form (see "Hugging Face image upload" below)
cd serverless/project_3_hf_upload && cp .env.example .env     # put HF_API_TOKEN and API_NINJAS_KEY in .env
cd .. && npm run deploy:hf                                    # API Gateway + 2 Lambdas + DynamoDB + S3
#   -> GET - https://xyz789.execute-api.us-east-1.amazonaws.com/prod/   <- open it, pick image + model
aws s3 rm s3://hf-image-uploads-<account-id>-prod --recursive && npm run remove:hf   # clean up

# 12c. Lecture 8 (optional): myauto.ge photos -> S3 -> Rekognition -> DynamoDB (see "myauto.ge photos" below)
cd serverless && npm run deploy:myauto && cd ..               # bucket + Lambda + table rekognitionAnalysesDB
poetry run python myauto_manager.py download --pages 1 --limit 5 --max-photos 3 --zip
poetry run python myauto_manager.py upload --bucket myauto-images-<account-id>-dev
poetry run python myauto_manager.py results --limit 5         # labels + text found by Rekognition
aws s3 rm s3://myauto-images-<account-id>-dev --recursive && cd serverless && npm run remove:myauto

# 13. clean up (the bucket must be empty before deleting)
poetry run s3-manager bucket delete my-unique-bucket-2026
```

Example output:

```text
$ poetry run s3-manager bucket create my-unique-bucket-2026
INFO: Creating bucket 'my-unique-bucket-2026' in region eu-central-1...
INFO: Bucket 'my-unique-bucket-2026' created successfully.
Bucket 'my-unique-bucket-2026' created in eu-central-1.

$ poetry run s3-manager bucket ensure my-unique-bucket-2026
INFO: Bucket 'my-unique-bucket-2026' already exists, skipping creation.
Bucket 'my-unique-bucket-2026' already exists.

$ poetry run s3-manager bucket delete bucket-that-does-not-exist
Bucket 'bucket-that-does-not-exist' does not exist. Nothing to delete.

$ poetry run s3-manager bucket delete some-bucket -y
INFO: Deleting bucket 'some-bucket'...
ERROR: The bucket is not empty. Delete its objects first. (BucketNotEmpty)

$ poetry run s3-manager object upload ./video.mp4 my-unique-bucket-2026
INFO: File is 120.0 MiB, using the 'large' upload method.
INFO: Starting multipart upload of 'video.mp4' to s3://my-unique-bucket-2026/video.mp4 (12 parts of 10 MiB)...
INFO: Uploaded part 1/12.
...
INFO: Uploaded part 12/12.
INFO: Upload finished.
Uploaded to s3://my-unique-bucket-2026/video.mp4 (large upload)

$ poetry run s3-manager object upload ./fake.jpg my-unique-bucket-2026 --by-type
INFO: Detected type image/png, uploading into folder 'png/'.
INFO: File is 0.0 MiB, using the 'small' upload method.
INFO: Uploading 'fake.jpg' to s3://my-unique-bucket-2026/png/fake.jpg in one request...
INFO: Upload finished.
Uploaded to s3://my-unique-bucket-2026/png/fake.jpg (small upload)

$ poetry run s3-manager lifecycle set my-unique-bucket-2026
INFO: Setting lifecycle rule 'expire-all-after-120-days' on 'my-unique-bucket-2026'...
INFO: Lifecycle policy applied.
Lifecycle policy set on 'my-unique-bucket-2026': objects in the bucket are deleted 120 days after creation.

$ poetry run s3-manager object file my-unique-bucket-2026 dev/photo.jpg
s3://my-unique-bucket-2026/dev/photo.jpg exists (48213 bytes, image/jpeg).
Pass -del to delete it.

$ poetry run s3-manager object file my-unique-bucket-2026 dev/photo.jpg -del
INFO: Deleting s3://my-unique-bucket-2026/dev/photo.jpg...
INFO: Object deleted.
Object 's3://my-unique-bucket-2026/dev/photo.jpg' deleted.

$ poetry run s3-manager object file my-unique-bucket-2026 dev/photo.jpg -del
Object 's3://my-unique-bucket-2026/dev/photo.jpg' does not exist. Nothing to delete.

$ poetry run s3-manager bucket organize my-unique-bucket-2026 -ext
INFO: Moving s3://my-unique-bucket-2026/demo.csv to csv/demo.csv...
INFO: Moving s3://my-unique-bucket-2026/image.jpg to jpg/image.jpg...
INFO: Moving s3://my-unique-bucket-2026/users.csv to csv/users.csv...
csv - 2
jpg - 1

$ poetry run s3-manager host deploy beka-site-2026 static_web_page/index.html
INFO: Creating bucket 'beka-site-2026' in region us-east-1...
INFO: Bucket 'beka-site-2026' created successfully.
INFO: Disabling Block Public Access for 'beka-site-2026'...
INFO: Applying bucket policy to 'beka-site-2026'...
INFO: Bucket policy applied.
INFO: Turning on static website hosting for 'beka-site-2026'...
INFO: Static website hosting turned on.
INFO: Uploading static_web_page/index.html to s3://beka-site-2026/index.html (text/html; charset=utf-8)...
Uploaded 1 file(s) to 'beka-site-2026'.
Website: http://beka-site-2026.s3-website-us-east-1.amazonaws.com

$ poetry run python main.py host beka-demo-site-2026 --source static_web_page/html_demo_site
INFO: Creating bucket 'beka-demo-site-2026' in region us-east-1...
INFO: Bucket 'beka-demo-site-2026' created successfully.
INFO: Disabling Block Public Access for 'beka-demo-site-2026'...
INFO: Applying bucket policy to 'beka-demo-site-2026'...
INFO: Bucket policy applied.
INFO: Turning on static website hosting for 'beka-demo-site-2026'...
INFO: Static website hosting turned on.
INFO: Uploading static_web_page/html_demo_site/LICENSE to s3://beka-demo-site-2026/LICENSE (text/plain; charset=utf-8)...
INFO: Uploading static_web_page/html_demo_site/README.md to s3://beka-demo-site-2026/README.md (text/markdown; charset=utf-8)...
INFO: Uploading static_web_page/html_demo_site/about.html to s3://beka-demo-site-2026/about.html (text/html; charset=utf-8)...
INFO: Uploading static_web_page/html_demo_site/images/background.jpg to s3://beka-demo-site-2026/images/background.jpg (image/jpeg)...
INFO: Uploading static_web_page/html_demo_site/images/large-profile.jpg to s3://beka-demo-site-2026/images/large-profile.jpg (image/jpeg)...
INFO: Uploading static_web_page/html_demo_site/images/small-profile.jpeg to s3://beka-demo-site-2026/images/small-profile.jpeg (image/jpeg)...
INFO: Uploading static_web_page/html_demo_site/index.html to s3://beka-demo-site-2026/index.html (text/html; charset=utf-8)...
Uploaded 7 file(s) to 'beka-demo-site-2026'.
Website: http://beka-demo-site-2026.s3-website-us-east-1.amazonaws.com

$ poetry run s3-manager host deploy beka-react-2026 static_web_page/react-app
ERROR: No index.html in 'static_web_page/react-app'. React project? Run 'npm run build' first and pass the dist/ folder.

$ poetry run s3-manager object upload-url https://www.python.org/ my-unique-bucket-2026
INFO: Downloading https://www.python.org/...
INFO: Downloaded 52508 bytes, detected type: text/html.
ERROR: Unsupported file type 'text/html'. Allowed: .bmp, .jpg, .jpeg, .png, .webp, .mp4.
```

Logs (`INFO:`, `ERROR:`) are written to **stderr** and results to **stdout**, so results can be
redirected without the logs:

```bash
poetry run s3-manager policy get my-unique-bucket-2026 > policy.json
```

## CLI commands

Global option: `-v` / `--verbose` shows debug logs and full error details. It goes before the
command: `s3-manager -v bucket list`.

| Command | Description |
|---|---|
| `bucket list` | List all buckets |
| `bucket create NAME [--enable-acl] [--region R] [-vers\|--versioning]` | Create a bucket in `AWS_REGION`, or in `--region`. `--enable-acl` allows object ACLs. `-vers` enables versioning right after creating it. |
| `bucket ensure NAME [--enable-acl]` | Create the bucket only if it does not exist, otherwise report that it exists |
| `bucket delete NAME [-y]` | Delete an empty bucket if it exists, otherwise report that it does not exist. Asks for confirmation unless `-y` is given. |
| `bucket exists NAME` | Check if a bucket exists (exit code `0` = yes, `1` = no) |
| `bucket versioning NAME [-vs\|--status] [--enable\|--suspend]` | `-vs`: show whether versioning is enabled, suspended or was never enabled. `--enable` / `--suspend` change it first. |
| `bucket encryption NAME [-es\|--status] [--enable]` | `--enable`: encrypt new objects by default with SSE-S3 (`AES256`). `-es`: show the default encryption algorithm. One of them is required. |
| `bucket organize NAME [-ext\|--by-extension] [--unknown]` | With `-ext`: move every file in the bucket root into a folder named after its extension (`image.jpg` → `jpg/image.jpg`) and print the number of moved files per extension (`csv - 2`). Files already in a folder are left alone, files without an extension too unless `--unknown` is given (then they go to `unknown/`). Without the flag: show a hint (exit code `1`). |
| `object upload PATH BUCKET [--key KEY] [--method auto\|small\|large\|upload_file\|upload_fileobj] [--threshold-mb 100] [--part-size-mb 10] [--validate-mime]` | Upload a local file. Key defaults to the file name. `auto` uses a multipart upload for files of at least `--threshold-mb`, otherwise one request. `upload_file` / `upload_fileobj` let boto3 manage the transfer. `--validate-mime` only accepts the media types listed below. |
| `object list BUCKET [--prefix P]` | List every object (or only those under `--prefix`) with size and last change date, plus the total |
| `object upload-url URL BUCKET [--key KEY]` | Download a file from a URL and upload it to S3. Only `.bmp`, `.jpg`, `.jpeg`, `.png`, `.webp`, `.mp4` are accepted. |
| `object set-acl BUCKET KEY [--acl public-read\|private]` | Set the ACL of one object |
| `object file BUCKET KEY [-del\|--delete \| -ver\|--versions \| -rp\|--restore-previous \| -rbt\|--rollback-to VERSION_ID]` | With `-del`: delete the object if it exists, otherwise report that it does not exist. With `-ver`: show the number of versions and when each was created. With `-rp`: upload the second-to-last version again as a new version (needs at least 2 versions). With `-rbt VERSION_ID`: the same for any version id shown by `-ver`. Without a flag: show its size and Content-Type (exit code `1` if it does not exist). Only one flag at a time. |
| `object old-versions BUCKET KEY [KEY...] [--months 6] [--dry-run] [-y]` | For each key: list its versions (old ones are marked), then **permanently** delete every version created more than `--months` months ago. The latest version is never deleted. Asks for confirmation unless `-y`; `--dry-run` deletes nothing. A missing key is reported and skipped (exit code `1` at the end). `--months 0` treats every non-latest version as old. |
| `policy generate-public-read BUCKET [--prefix P ...]` | Print a public-read policy (does not change anything). With `--prefix`, only those folders are public. |
| `policy create BUCKET` | Apply the public-read policy to the bucket |
| `policy get BUCKET` | Show the current bucket policy |
| `policy ensure BUCKET [--prefix P ...]` | If the bucket has no policy, turn off Block Public Access and make the given folders public (default: `dev/` and `test/`). If it has one, report it and change nothing. |
| `policy create-multiple BUCKET [-y]` | Turn off Block Public Access and apply the lecture's multiple policy: everyone can list versions, read objects, read/change object ACLs and **delete objects**. Asks for confirmation unless `-y`. Test buckets only. |
| `policy set-public BUCKET` | Turn off Block Public Access and apply the public-read policy |
| `lifecycle set BUCKET [--days 120] [--prefix P]` | Delete objects `--days` days after creation (whole bucket, or only under `--prefix`). Replaces existing lifecycle rules. |
| `lifecycle get BUCKET` | Show the current lifecycle rules |
| `lifecycle delete BUCKET [-y]` | Remove all lifecycle rules (asks for confirmation unless `-y`) |
| `host deploy BUCKET (PATH \| --source PATH) [--spa \| --error-document KEY] [--region R] [--open]` | Host a website in one step: create the bucket if it does not exist, turn off Block Public Access, apply a public-read policy for the whole bucket (**replaces** an existing bucket policy), turn on website hosting, upload, print the URL. PATH is an `index.html` or a folder with `index.html` at the top (a React app: its `dist/` folder), given as argument or with `--source` / `-s`. `--spa` also shows `index.html` for unknown paths. `--error-document error.html` shows that page instead (it must be in the folder, or next to the deployed file, which then uploads it too). `--open` opens the website in the browser. |
| `host BUCKET --source PATH [options]` | Shortcut for `host deploy`: a first word that is not a host subcommand is the bucket. Same options as `host deploy`. A bucket named like a subcommand (`status`, `delete`, ...) needs `host deploy`. |
| `host config BUCKET (--enable\|--disable) [--spa \| --error-document KEY] [--open]` | Only turn website hosting on (index document `index.html`) or off. Files and policy are not changed. With `--error-document` it warns if that key is not in the bucket yet. |
| `host upload BUCKET PATH [--prefix P]` | Only upload a website file or folder (subfolders kept) with the right Content-Type and Cache-Control |
| `host status BUCKET [--open]` | Show whether website hosting is on, its index and error page, and the website URL |
| `host delete BUCKET [--purge] [-y]` | Take a website down: turn website hosting off. With `--purge` also delete every object in the bucket. The bucket and its policy stay. Asks for confirmation unless `-y`. |
| `detect deploy BUCKET [--provider api-ninjas\|huggingface] [--function-name object-detection] [--role-arn ARN]` | Create (or update) the object detection Lambda function in the bucket's region with the API key from `.env`, allow S3 to call it, and call it for every new `.jpg` / `.jpeg` / `.png` in the bucket. |
| `detect image BUCKET FILE [--key K] [--timeout 60] [--min-confidence 0.5] [--output FILE]` | Upload an image (type checked with python-magic), wait for the `.json` result the function writes, and print each object with its confidence and box. `--output` also saves the model's full answer to a local file. |
| `detect local FILE [--provider ...] [--min-confidence 0.5]` | Send an image straight to the API, without AWS (to test the key) |
| `detect delete BUCKET [--function-name ...] [-y]` | Remove the image triggers from the bucket and delete the function. Images and results stay. |
| `organize deploy BUCKET [--function-name organize-by-extension] [--role-arn ARN] [--unknown]` | Create (or update) the organize Lambda function in the bucket's region, allow S3 to call it, and call it for every new object in the bucket. New root-level files are moved to `<extension>/<name>`; with `--unknown` files without an extension go to `unknown/`. Refuses a bucket that has the detection trigger (exit code `1`). |
| `organize delete BUCKET [--function-name ...] [-y]` | Remove the trigger from the bucket and delete the function. Moved files stay where they are. |
| `analyze deploy BUCKET [--apis classification,objectdetection,celebrity,ocr] [--result-bucket B] [--function-name image-analysis] [--role-arn ARN]` | Create (or update) the image analysis Lambda function in the bucket's region (timeout 60 s) with the API key from `.env`, allow S3 to call it, and call it for every new `.jpg` / `.jpeg` / `.png` (`s3:ObjectCreated:*`). Each API answer is saved as `json/{api_type}_{image_name}.json` in the same bucket or in `--result-bucket`. `--apis` chooses the endpoints. Refuses a bucket that has the detect or organize trigger (exit code `1`). |
| `analyze image BUCKET FILE [--key K] [--timeout 90] [--output-dir DIR] [--function-name ...]` | Read the API types and result bucket from the deployed function, upload the image (type checked with python-magic), wait for every `json/..._<name>.json` and print one summary line per API (labels with confidence, OCR text, celebrity names, or the error). `--output-dir` also saves the JSON files locally (`DIR/json/ocr_sample.json`, ...). |
| `analyze local FILE [--apis ...] [--output-dir DIR]` | Send an image straight to the API Ninjas endpoints, without AWS (to test the key and see which endpoints answer) |
| `analyze delete BUCKET [--function-name ...] [-y]` | Remove the image analysis triggers from the bucket and delete the function. Images and `json/` results stay. |
| `quote [BUCKET] --inspire [AUTHOR] [--save] [--key KEY]` | `--inspire`: print a random quote; `--inspire "AUTHOR"`: a random quote by that author (full name or slug, exit code `1` if the API has none). `--save`: also save the quote as JSON in BUCKET, under `quotes/<author-slug>/<id>.json` or `--key` (`.json` is added if missing). BUCKET goes before `--inspire`. Without `--inspire`: show a hint (exit code `1`). |

Every command has its own help, e.g. `poetry run s3-manager object upload --help`.

## Lecture functions

All functions from the lecture are implemented. Each one is a plain function that receives the
boto3 client, and the CLI commands call them:

| Function | Module | Used by command |
|---|---|---|
| `init_client()` | `client.py` | every command |
| `list_buckets()` | `buckets.py` | `bucket list` |
| `create_bucket()` | `buckets.py` | `bucket create`, `bucket ensure` |
| `delete_bucket()` | `buckets.py` | `bucket delete` |
| `bucket_exists()` | `buckets.py` | `bucket exists`, `bucket ensure`, `bucket delete` |
| `download_file_and_upload_to_s3()` | `objects.py` | `object upload-url` |
| `set_object_access_policy()` | `objects.py` | `object set-acl` |
| `generate_public_read_policy()` | `policies.py` | `policy generate-public-read`, `policy create`, `policy ensure` |
| `create_bucket_policy()` | `policies.py` | `policy create`, `policy set-public`, `policy ensure` |
| `read_bucket_policy()` | `policies.py` | `policy get`, `policy ensure` |

Added for the lecture 3 assignment (small / large uploads, MIME validation, lifecycle policy):

| Function | Module | Used by command |
|---|---|---|
| `upload_file()` | `objects.py` | `object upload` (picks the method below) |
| `upload_small_file()` | `objects.py` | `object upload --method small` |
| `upload_large_file()` | `objects.py` | `object upload --method large` |
| `validate_media_type()` | `objects.py` | `object upload --validate-mime`, `object upload-url` |
| `create_expiration_rule()` | `lifecycle.py` | `lifecycle set` |
| `set_lifecycle_policy()` | `lifecycle.py` | `lifecycle set` |
| `read_lifecycle_policy()` | `lifecycle.py` | `lifecycle get` |
| `delete_lifecycle_policy()` | `lifecycle.py` | `lifecycle delete` |

Added for the "delete a file with a flag" assignment:

| Function | Module | Used by command |
|---|---|---|
| `get_object_info()` | `objects.py` | `object file` (checks the object exists) |
| `delete_object()` | `objects.py` | `object file -del` |

Added for the versioning assignment:

| Function | Module | Used by command |
|---|---|---|
| `get_bucket_versioning()` | `buckets.py` | `bucket versioning -vs` |
| `set_bucket_versioning()` | `buckets.py` | `bucket versioning --enable`, `--suspend` |
| `list_object_versions()` | `objects.py` | `object file -ver` |
| `restore_previous_version()` | `objects.py` | `object file -rp` |

Added for the "delete versions older than 6 months" assignment (the Catch UP 2 script has no
such feature):

| Function | Module | Used by command |
|---|---|---|
| `list_object_versions()` | `objects.py` | `object old-versions` (checks the versions of each file) |
| `months_ago()` | `objects.py` | `object old-versions --months` (the cutoff date) |
| `select_old_versions()` | `objects.py` | `object old-versions` (old versions except the latest) |
| `delete_object_version()` | `objects.py` | `object old-versions` (permanent delete) |

Added from the Catch UP 2 lecture script (lecture 4), which shows a whole argparse CLI. Its
features were ported into the Typer commands above instead of copying the script:

| Function | Module | Used by command | Catch UP 2 flag |
|---|---|---|---|
| `init_client(region)` | `client.py` | `bucket create --region` | `-region` |
| `set_bucket_versioning()` | `buckets.py` | `bucket create -vers` | `-cb -vers True` |
| `set_bucket_encryption()` | `buckets.py` | `bucket encryption --enable` | `-ben` |
| `read_bucket_encryption()` | `buckets.py` | `bucket encryption -es` | `-rben` |
| `get_objects()` | `objects.py` | `object list` | `-lo` |
| `upload_managed_file()` | `objects.py` | `object upload --method upload_file` | `-u_t upload_file` |
| `upload_file_object()` | `objects.py` | `object upload --method upload_fileobj` | `-u_t upload_fileobj` |
| `rollback_to_version()` | `objects.py` | `object file -rbt VERSION_ID` | `-r_b_t` |
| `organize_by_extension(include_unknown=True)` | `objects.py` | `bucket organize -ext --unknown` | `-o_b` |
| `generate_multiple_policy()` | `policies.py` | `policy create-multiple` | `-amp` |

Added for the static website assignment, based on the lecture 5 catch-up script
(`host_static/host_web_configuration.py` and `host_static/host_web_page_files.py`):

| Function | Module | Used by command | Lecture 5 flag |
|---|---|---|---|
| `set_bucket_website_policy()` | `website.py` | `host config --enable/--disable`, `host deploy` | `host --website_configuration True` |
| `static_web_page_file()` | `website.py` | `host upload`, `host deploy` | `host --host_static index.html` |
| `read_bucket_website()` | `website.py` | `host status` | – |
| `website_content_type()`, `cache_control()` | `website.py` | headers of every uploaded file | – |
| `website_url()`, `get_bucket_region()` | `website.py`, `buckets.py` | prints the website address | – |
| `host_static_website()` | `website.py` | `host deploy` (all steps at once) | – |

The lecture's `bucket --assign_read_policy` step is `create_bucket_policy()`, which already existed.

The lecture 5 script also comes in a version with CLI arguments (`s3staticwebpagewithargs`), which
adds a `host` subcommand to its argparse CLI. Every argument of it already has a Typer equivalent:

| Lecture 5 argument | What it does | s3-manager |
|---|---|---|
| `host BUCKET_NAME` | bucket of the website (required) | `host ... BUCKET` |
| `-wc True` / `--website_configuration True` | `put_bucket_website` with `index.html` | `host config BUCKET --enable` |
| `-wc False` | `delete_bucket_website` | `host config BUCKET --disable` |
| `-hs NAME` / `--host_static NAME` | upload `static_web_page/NAME` (a file or a folder) | `host upload BUCKET PATH` (any path) |

My own arguments, added for the "experiment by adding your own custom arguments" task:

| Argument | Function | What it does |
|---|---|---|
| `host deploy/config --error-document error.html` | `find_error_document()`, `set_bucket_website_policy(error_document=)` | custom 404 page; the lecture has `ErrorDocument` commented out |
| `host deploy/config/status --open` | `typer.launch()` | opens the website in the browser |
| `host delete [--purge]` | `delete_website()` | turns hosting off, with `--purge` deletes every object |

Added for the "host a webpage's source code with a single command" task
(`python main.py host "my-s3-static-host" --source "project_folder"`). The source is
[do-community/html_demo_site](https://github.com/do-community/html_demo_site) (MIT, its `LICENSE` is
kept), downloaded to `static_web_page/html_demo_site/`. `main.py` runs the same Typer CLI as
`s3-manager`, and `host BUCKET --source FOLDER` runs `host deploy`, which already did every step:

| Task step | Function | Module |
|---|---|---|
| upload the source code to the bucket (argument) | `ensure_bucket()`, `static_web_page_file()` | `buckets.py`, `website.py` |
| configure the bucket with `WebsiteConfiguration` | `set_bucket_website_policy()` (`put_bucket_website`) | `website.py` |
| set the permissions | `disable_block_public_access()`, `generate_public_read_policy()`, `create_bucket_policy()` | `policies.py` |
| return the URL of the static webpage | `website_url()`, `get_bucket_region()` | `website.py`, `buckets.py` |
| all of it in one command | `host_static_website()`, `DefaultDeployGroup` | `website.py`, `cli.py` |

Added for the lecture 5 Lambda example (`lambda_1.py`: S3 trigger → object detection API →
JSON next to the image). The function is in `aws_lambda/object_detection.py`; the CLI deploys it:

| Function | Module | Used by |
|---|---|---|
| `lambda_handler()` | `aws_lambda/object_detection.py` | Lambda, for every new image in the bucket |
| `query_image()` | `aws_lambda/object_detection.py` | picks the provider from `PROVIDER` |
| `query_api_ninjas()` | `aws_lambda/object_detection.py` | default provider (`API_NINJAS_KEY`) |
| `query_huggingface()` | `aws_lambda/object_detection.py` | `PROVIDER=huggingface` (`HF_API_TOKEN`) |
| `build_lambda_zip()`, `deploy_detection_lambda()` | `detection.py` | `detect deploy` (create or update the function) |
| `allow_s3_invoke()`, `set_detection_trigger()` | `detection.py` | `detect deploy` (the S3 trigger the lecture sets up in the console) |
| `wait_for_result()`, `normalize_detections()` | `detection.py` | `detect image` |
| `query_detection_api()` | `detection.py` | `detect local` |
| `remove_object_detection()` | `detection.py` | `detect delete` |

Added for the lecture 5 Lambda assignment ("write a Lambda function that moves a file stored as
an S3 object into a folder corresponding to its file extension", role `LabRole`):

| Function | Module | Used by |
|---|---|---|
| `lambda_handler()` | `aws_lambda/organize_by_extension.py` | Lambda, for every new object in the bucket |
| `extension_folder()`, `move_object()` | `aws_lambda/organize_by_extension.py` | the handler (same rules as in `objects.py`, copied because the function is deployed on its own) |
| `deploy_organizer()`, `set_organize_trigger()` | `organizer.py` | `organize deploy` (reuses `build_lambda_zip()`, `deploy_detection_lambda()`, `allow_s3_invoke()` from `detection.py`) |
| `remove_organizer()` | `organizer.py` | `organize delete` |

Added for the Lambda + API Ninjas assignment ("adapt the AWS Lambda lecture, replacing the Hugging
Face integration with API Ninjas; on `s3:ObjectCreated:*` read the image as a byte stream, send it
to image classification, object detection, celebrity recognition and OCR, save each JSON as
`json/{api_type}_{image_name}.json`"). The function is in `aws_lambda/image_analysis.py`:

| Function | Module | Used by |
|---|---|---|
| `lambda_handler()` | `aws_lambda/image_analysis.py` | Lambda, for every new image in the bucket |
| `read_image()` | `aws_lambda/image_analysis.py` | the handler: `download_fileobj` into a `BytesIO` (the image as a byte stream, like the lecture) |
| `query_api_ninjas()` | `aws_lambda/image_analysis.py` | POST the image to classification, object detection and OCR (the lecture's function, now with the URL as argument) |
| `query_celebrity()`, `celebrity_name()` | `aws_lambda/image_analysis.py` | the celebrity API, searched with the name from the file name |
| `query_api()`, `analyze_image()` | `aws_lambda/image_analysis.py` | call every API type from `API_TYPES`, in parallel |
| `result_key()`, `save_result()` | `aws_lambda/image_analysis.py` | `json/{api_type}_{image_name}.json` in the bucket or `RESULT_BUCKET` |
| `deploy_image_analysis()`, `check_free_bucket()` | `analysis.py` | `analyze deploy` (reuses `build_lambda_zip()`, `deploy_detection_lambda()`, `allow_s3_invoke()`, `set_detection_trigger()` from `detection.py`) |
| `read_function_settings()`, `analyze_image()`, `summarize_result()`, `save_results()` | `analysis.py` | `analyze image` |
| `query_analysis_api()`, `analyze_local()` | `analysis.py` | `analyze local` |
| `remove_image_analysis()` | `analysis.py` | `analyze delete` |

Added for the lecture 5 "inspire" script (`main.py` with `get_quote()` and `print_quote()`, turned
into the `quote` command with `--inspire` and `--save`):

| Function | Module | Used by |
|---|---|---|
| `get_quote(author=None)` | `quotes.py` | `quote --inspire [AUTHOR]` |
| `format_quote()` (the lecture's `print_quote()`, returns the text so the CLI prints it) | `quotes.py` | `quote --inspire` |
| `quote_key()`, `save_quote()` | `quotes.py` | `quote BUCKET --inspire --save` |

Lecture 6 (Serverless Framework projects in `serverless/`, deployed with `npm run deploy:*`, not
with the CLI). The lecture's function names are kept:

| Function | File | What it does |
|---|---|---|
| `lambda_handler()` | `serverless/project_1_form/handler.py` | `POST /`: checks the 6 form fields and saves them (400 / 500 / 200 answers) |
| `save_to_dynamodb()` | `serverless/project_1_form/handler.py` | one form → one DynamoDB item (`id`, the fields, `createdAt`, `updatedAt`) |
| `show_form()`, `api_url()` | `serverless/project_1_form/handler.py` | `GET /`: the form page with this API's URL already written into it |
| `response()`, `read_body()`, `missing_fields()` | `serverless/project_1_form/handler.py` | API Gateway answer with CORS header, JSON body parsing, validation |
| `start_processing_media()` | `serverless/project_2_rekognition/handler.py` | S3 trigger: images → labels now, `.mp4` → start a video job |
| `get_image_labels()` | `serverless/project_2_rekognition/handler.py` | Rekognition `DetectLabels` (10 labels) |
| `start_video_label_detection()` | `serverless/project_2_rekognition/handler.py` | Rekognition `StartLabelDetection`, reporting to the SNS topic |
| `handle_label_detection()` | `serverless/project_2_rekognition/handler.py` | SNS trigger: the video job is done, save its labels |
| `get_video_labels()`, `summarize_video_labels()` | `serverless/project_2_rekognition/handler.py` | read every page of video labels, one entry per label name |
| `make_item()`, `put_labels_in_db()` | `serverless/project_2_rekognition/handler.py` | floats → `Decimal`, save one item per file in DynamoDB |
| `media_extension()` | `serverless/project_2_rekognition/handler.py` | lower-case extension of the decoded key |

Lecture 8 (`serverless/project_3_hf_upload/`, `npm run deploy:hf`). The names of the lecturer's
`lecture_8/lambda_function.py` are kept:

| Function | File | What it does |
|---|---|---|
| `lambda_handler()` | `serverless/project_3_hf_upload/handler.py` | `POST /`: validate → image to S3 → model → result to DynamoDB (200 / 400 / 500 / 502) |
| `query_image()` | `serverless/project_3_hf_upload/handler.py` | the lecturer's router: `api-ninjas/objectdetection` → API Ninjas, every other model → Hugging Face |
| `query_huggingface()` | `serverless/project_3_hf_upload/handler.py` | `urllib3` POST of the image bytes to `router.huggingface.co/hf-inference/models/<model>` with the Bearer token |
| `query_api_ninjas()` | `serverless/project_3_hf_upload/handler.py` | multipart POST (field `image`) to `api.api-ninjas.com/v1/objectdetection` with `X-Api-Key` |
| `provider_of()`, `missing_credentials()`, `error_message()` | `serverless/project_3_hf_upload/handler.py` | which service runs a model, its key configured?, the 502 text (402 → "credits are used up, pick API Ninjas") |
| `save_to_dynamodb()` | `serverless/project_3_hf_upload/handler.py` | one upload → one item (`id`, `model`, `provider`, `bucket`, `imageKey`, `status`, `providerStatus`, `result` with `Decimal` scores, `resultRaw`, timestamps) |
| `upload_to_s3()`, `safe_file_name()` | `serverless/project_3_hf_upload/handler.py` | `put_object` to `uploads/<id>/<clean file name>` |
| `validate_request()`, `decode_image()`, `detect_image_type()` | `serverless/project_3_hf_upload/handler.py` | allowed model, base64, ≤ 4 MB, real JPEG / PNG / GIF / WEBP by magic bytes |
| `show_form()`, `api_url()` | `serverless/project_3_hf_upload/handler.py` | `GET /`: the page with CSS, JS, API URL and the model list (`MODELS`) written in |
| `response()`, `read_body()`, `to_dynamodb_value()` | `serverless/project_3_hf_upload/handler.py` | API Gateway answer with CORS, JSON body parsing, floats → `Decimal` |

The script's `-u_t put_object` and `-u_t multipart_upload` were already here as `--method small`
and `--method large`, and `-l_v` as `object file -ver`.

Differences from the lecture code:

- Functions don't `print` or return `False` on errors. They log with `logging` and let the
  exception go up, and the CLI turns it into one readable error line.
- `download_file_and_upload_to_s3()` checks the file type with python-magic instead of always
  sending `image/jpg` (see [File type validation](#file-type-validation)).
- The lecture's `upload_file()` always used the key `hello.txt` and its return value is `None`
  (boto3's `upload_file` returns nothing), so checking `response["ResponseMetadata"]` crashes.
  Here the key comes from the file name or `--key`, and errors are raised as exceptions.
- Catch UP 2 bugs that are fixed here: `put_object(ExtraArgs=...)` fails (`put_object` takes
  `ContentType=` directly), `multiple_policy` uses `"Resource": "*"`, which a bucket policy rejects
  (here the bucket ARN and the `bucket/*` ARN), organizing lists the whole bucket and so moves
  already sorted files again (`csv/a.csv` → `csv/csv/a.csv`), an empty bucket or an object without
  versions crashes with `KeyError`, the multipart upload is never aborted on errors, and
  `LocationConstraint` is always sent, which fails in `us-east-1`.
- Lecture 5 static site bugs that are fixed here: only `.html` and `.css` files are uploaded, so a
  React build loses its `.js`, `.svg` and `.json` files without any message; python-magic says
  `text/plain` for CSS and JavaScript (here the extension decides); the URL always uses
  `s3-website-REGION`, which is wrong for newer regions like `eu-central-1`
  (`s3-website.eu-central-1`); the region comes from an env variable instead of the bucket; and there
  is no error document, so a React app can't handle unknown paths.
- Lecture 5 Lambda bugs that are fixed here: the object key from the S3 event is used as it is, but
  S3 URL-encodes it (`my photo.jpg` arrives as `my+photo.jpg`), so `download_fileobj` fails for
  names with spaces (here `unquote_plus`); every file that is not `.json` is sent to the API, also
  `.txt` or `.pdf` (here only images, and the trigger itself only fires for images, so the `.json`
  result can't call the function again); an API error (wrong key, 401) is saved as if it were a
  result (here `{"error", "status"}` and a log line); the JSON is uploaded without a Content-Type;
  and the code contains a placeholder Hugging Face token as default (here an empty default and a
  clear error).
- Lecture 5 inspire bugs that are fixed here: every error is caught and printed, then `{}` is
  returned, so `print_quote()` crashes with `KeyError` (here the error goes up and is shown as one
  line); the API answers an unknown author with `{}` and status 200, which also ends in that
  `KeyError` (here "No quotes found for author ..."); and `urlopen` has no timeout (here 10 seconds).
- Lecture 6 changes: Project 1's `serverless.yml` now also creates the DynamoDB table and the API
  Gateway (both were made by hand in the console), and Project 2 keeps a video's labels under
  DynamoDB's 400 KB item limit. The full lists are in
  [Server-less form](#server-less-form-lecture-6-project-1) and
  [Image and video analysis with Rekognition](#image-and-video-analysis-with-rekognition-lecture-6-project-2).
- The lecture fixes the permissions issue with `delete_public_access_block()`. This tool uses
  `put_public_access_block()` with all four settings set to `False`, which has the same effect but
  keeps an explicit configuration on the bucket. It is a separate step (`policy set-public`,
  `policy ensure`) rather than hidden inside `create_bucket_policy()`.

## Project structure

```text
s3-manager/
├── src/s3_manager/
│   ├── cli.py         # Typer commands, logging setup, error handling
│   ├── client.py      # init_client(region): reads .env and creates the boto3 client
│   ├── buckets.py     # list_buckets, create_bucket, delete_bucket, bucket_exists, get_bucket_region,
│   │                  # get_bucket_versioning, set_bucket_versioning,
│   │                  # set_bucket_encryption, read_bucket_encryption
│   ├── objects.py     # upload_file (small / large / upload_file / upload_fileobj),
│   │                  # download_file_and_upload_to_s3, set_object_access_policy, get_objects,
│   │                  # get_object_info, delete_object, list_object_versions, restore_previous_version,
│   │                  # rollback_to_version, months_ago, select_old_versions, delete_object_version,
│   │                  # extension_folder, move_object, organize_by_extension
│   ├── policies.py    # generate_public_read_policy, generate_multiple_policy, create_bucket_policy,
│   │                  # read_bucket_policy
│   ├── lifecycle.py   # set_lifecycle_policy, read_lifecycle_policy, delete_lifecycle_policy
│   ├── website.py     # set_bucket_website_policy, read_bucket_website, static_web_page_file,
│   │                  # website_content_type, cache_control, website_url, find_error_document,
│   │                  # host_static_website, delete_website
│   ├── detection.py   # build_lambda_zip, deploy_detection_lambda, allow_s3_invoke,
│   │                  # set_detection_trigger, wait_for_result, normalize_detections, ...
│   ├── organizer.py   # deploy_organizer, set_organize_trigger, remove_organizer
│   ├── analysis.py    # deploy_image_analysis, read_function_settings, analyze_image,
│   │                  # query_analysis_api, summarize_result, remove_image_analysis, ...
│   └── quotes.py      # get_quote, format_quote, quote_key, save_quote
├── aws_lambda/
│   ├── object_detection.py  # the Lambda function: lambda_handler, query_image, query_api_ninjas,
│   │                        # query_huggingface (deployed on its own, so no s3_manager imports)
│   ├── organize_by_extension.py  # the Lambda function: lambda_handler, extension_folder, move_object
│   ├── image_analysis.py    # the Lambda function: lambda_handler, read_image, query_api_ninjas,
│   │                        # query_celebrity, analyze_image, result_key, save_result
│   └── events/              # sample S3 events for the Lambda console's Test tab (s3_put_sample.json)
├── serverless/        # Lectures 6 and 8, deployed with Serverless Framework v3 (run `npm install` here once)
│   ├── package.json   # serverless@3 + npm scripts deploy:/remove: form, rekognition, hf, myauto
│   ├── project_1_form/          # Project 1: form -> API Gateway -> Lambda -> DynamoDB
│   │   ├── serverless.yml       # the functions, API Gateway (GET / and POST /) and the DynamoDB table
│   │   ├── handler.py           # lambda_handler, save_to_dynamodb, show_form, api_url, response
│   │   ├── static-web/          # index.html (the lecture's form), js/form.js, js/config.js
│   │   └── events/              # sample API Gateway events (post_form.json, get_form.json)
│   ├── project_2_rekognition/   # Project 2: S3 -> Lambda -> Rekognition (-> SNS -> Lambda) -> DynamoDB
│   │   ├── serverless.yml       # the functions, S3 triggers, SNS topic and the DynamoDB table
│   │   ├── handler.py           # start_processing_media, handle_label_detection, get_image_labels, ...
│   │   └── events/              # sample S3 and SNS events (s3_put_image.json, sns_video_done.json, ...)
│   ├── project_3_hf_upload/     # Lecture 8: form -> API Gateway -> Lambda -> S3 + Hugging Face / API Ninjas + DynamoDB
│   │   ├── serverless.yml       # the functions, API Gateway (GET / and POST /), DynamoDB table, S3 bucket
│   │   ├── handler.py           # lambda_handler, query_image, query_huggingface, query_api_ninjas, save_to_dynamodb, show_form
│   │   ├── .env.example         # HF_API_TOKEN=, API_NINJAS_KEY= (copy to .env, never committed)
│   │   ├── static-web/          # index.html, css/style.css, js/upload.js, js/config.js
│   │   └── events/              # sample API Gateway events (post_upload.json, get_form.json)
│   └── project_4_myauto_rekognition/  # Lecture 8 (optional): S3 -> Lambda -> Rekognition -> DynamoDB
│       ├── serverless.yml       # the bucket + S3 triggers (.jpg/.jpeg/.png), function, table rekognitionAnalysesDB
│       ├── handler.py           # start_processing_media, get_image_labels, get_image_text, put_analysis_in_db, ...
│       ├── diagram.drawio       # structural diagram of the service (open with draw.io)
│       └── events/              # sample S3 event (s3_put_car_image.json)
├── static_web_page/
│   ├── index.html     # the simple site: a page with my first and last name
│   ├── error.html     # custom 404 page for --error-document
│   ├── html_demo_site/  # source of github.com/do-community/html_demo_site (MIT) for main.py host
│   └── react-app/     # the React demo (Vite): npm install && npm run build -> dist/
├── main.py            # python main.py ... runs the same CLI as the s3-manager command
├── vpc_manager.py     # standalone argparse script: create / list / destroy a VPC with N public +
│                      # M private subnets (plan_subnets, create_infrastructure, list_vpcs, ...)
├── myauto_manager.py  # standalone argparse script: download myauto.ge photos, upload them to S3
│                      # recursively, show the Rekognition results (auto_page_n, upload_to_s3, ...)
├── ec2_manager.py     # standalone argparse script: launch / terminate an Amazon Linux 2023 instance
│                      # in an existing VPC + subnet, .pem 0400, SSH from your IP, port 22 check
├── tests/             # pytest unit tests for each module and the CLI (no AWS account needed)
├── .env.example       # template for the .env file
├── pyproject.toml     # project metadata and dependencies
└── poetry.lock        # exact versions of all dependencies
```

## How it works

### Layers

The code is split into three simple layers:

1. **`cli.py`** is the only part that talks to the user. It parses arguments, asks for confirmation,
   prints results and turns errors into short messages.
2. **`buckets.py`, `objects.py`, `policies.py`, `lifecycle.py`, `website.py`** contain plain functions that do the S3 work. They
   don't print anything; they return data or raise exceptions. Each function receives the boto3
   client as its first argument, which makes them easy to test with a fake client.
3. **`client.py`** is the only place that reads configuration from the environment.

For example, `s3-manager bucket create my-bucket` goes through these steps:

```text
cli.bucket_create()  →  client.init_client()  →  buckets.create_bucket(client, "my-bucket")  →  boto3  →  S3 API
```

### boto3 and the S3 client

`init_client()` loads `.env` with python-dotenv and creates a client with `boto3.client("s3", ...)`.
Creating the client does not connect to AWS yet. Each method call (for example
`client.create_bucket(...)`) becomes one signed HTTPS request to the S3 API, and the response
comes back as a Python dict. Because many storage services implement the same API, setting
`endpoint_url` is enough to use MinIO or LocalStack instead of AWS. An optional
`config=botocore.config.Config(...)` is passed on to boto3; `vpc_manager.py` uses it for more retries.

### A few S3 details I had to handle

- **Bucket names are global.** They are unique across all AWS accounts, so `my-bucket` is already
  taken. `head_bucket` returns 404 if a bucket doesn't exist and 403 if it exists but belongs to
  someone else, so `bucket_exists()` only returns `False` for 404.
- **The us-east-1 exception.** In every region except `us-east-1`, `create_bucket` needs a
  `LocationConstraint`. In `us-east-1` it must be left out.
- **Content-Type.** S3 stores metadata with each object. I set `Content-Type` (from the file
  extension, or from the file content when the extension is unknown or `--validate-mime` is used)
  so that browsers show images instead of downloading them.
- **Folders don't really exist.** A key like `images/photo.jpg` is just a string; the AWS console
  only displays it as a folder. Keys also have no leading slash, so a policy for `/dev/*` would
  match nothing. `--prefix /dev`, `--prefix dev` and `--prefix dev/` all mean the `dev/` folder.
- **Deleting a missing key succeeds.** `delete_object` returns success even if the key does not
  exist, so `object file -del` first calls `head_object` (`get_object_info()`) to tell "deleted"
  apart from "nothing to delete". In a bucket with versioning turned on, `delete_object` only adds a
  delete marker and the old versions stay (and are still billed).
- **`-del` is one flag.** CLI options with a single dash are usually one letter (`-y`), but Click
  (which Typer uses) also accepts longer names, so `-del` is not read as `-d -e -l`. `--delete` works too.

### Small vs large uploads

`object upload` has two ways to send a file, implemented with the low-level S3 calls so each step
is visible:

| | Small (`upload_small_file`) | Large (`upload_large_file`) |
|---|---|---|
| S3 API | one `put_object` request | `create_multipart_upload` → `upload_part` × N → `complete_multipart_upload` |
| Memory | whole file at once | one part at a time (default 10 MiB) |
| Limits | max 5 GiB | parts of at least 5 MiB (except the last), max 10,000 parts, objects up to 5 TiB |
| On a network error | the whole file is sent again | the upload is aborted with `abort_multipart_upload` |

With `--method auto` (the default) files of at least 100 MiB use the multipart upload, which is
where AWS recommends switching. `--threshold-mb` and `--part-size-mb` change these numbers.

Each `upload_part` call returns an `ETag` (a checksum of the part). `complete_multipart_upload` gets
the list of part numbers and ETags, and only then does S3 join the parts into one object. Until
then the parts are invisible in the bucket **but still stored and billed**. That's why any error
during the upload calls `abort_multipart_upload`, which deletes the parts that were already sent.

`--method upload_file` and `--method upload_fileobj` use boto3's **managed transfer** instead.
`upload_file` takes the file path and `upload_fileobj` an open file (or any file-like object, like the
`io.BytesIO` in `download_file_and_upload_to_s3`). boto3 then decides by itself: one request for
small files, a multipart upload from 8 MiB, with several parts sent in parallel threads and failed
parts retried. Less control and less to see, but less code. The Content-Type goes in
`ExtraArgs={"ContentType": ...}`, which only these managed calls accept (`put_object` takes
`ContentType=` directly).

### Default encryption

`bucket encryption NAME --enable` calls `put_bucket_encryption` with the rule
`{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}`: S3 encrypts every new object
with keys it manages (SSE-S3) when it stores it, and decrypts it when it is read, so downloads work
as before. Objects that are already in the bucket are not re-encrypted. Since January 2023 AWS does
this for every new bucket anyway, so `-es` usually shows `AES256` even without `--enable`; it shows
`aws:kms` for buckets that use KMS keys, and "no default encryption" if AWS answers with
`ServerSideEncryptionConfigurationNotFoundError` (e.g. some S3-compatible services).

### Lifecycle policy

A lifecycle configuration is a list of rules that S3 runs on its own, without any request from us.
`lifecycle set` creates this rule:

```json
{
  "ID": "expire-all-after-120-days",
  "Status": "Enabled",
  "Filter": {"Prefix": ""},
  "Expiration": {"Days": 120}
}
```

`"Expiration": {"Days": 120}` means every object is deleted 120 days after it was created
(uploaded). An empty prefix matches every object; `--prefix logs/` would only match keys starting
with `logs/`. A few details:

- S3 rounds the time up to the next midnight UTC and deletes expired objects in the background, so
  an object can stay visible a little longer, but you are not billed for it after it expired.
- `put_bucket_lifecycle_configuration` **replaces** the whole configuration, so setting a rule
  removes any other rules the bucket had.
- The rule also applies to objects that were uploaded before it was created: an object that is
  already older than 120 days is deleted soon after the rule is set.

### Versioning

With versioning enabled, S3 keeps every version of an object instead of overwriting it. Each
upload to the same key creates a new version with its own `VersionId`, and a normal download
returns the newest one (`IsLatest`).

- **Status.** `get_bucket_versioning` returns `Enabled` or `Suspended`. A bucket where versioning was
  never turned on has no `Status` at all, so the command reports "never been enabled". Versioning
  can't be turned off again once it was enabled, only suspended (new uploads overwrite, old
  versions stay).
- **Listing versions.** `list_object_versions` takes a `Prefix`, not an exact key, so `photo.jpg`
  would also return versions of `photo.jpg.bak`. `list_object_versions()` keeps only the exact key,
  goes through all pages with a paginator, and sorts the versions newest first. A version can't be
  changed after it is written, so its `LastModified` date is its creation date. Delete markers
  (created by deleting an object in a versioned bucket) have no content, so they are not counted.
  In a bucket without versioning an object has one version with the id `null`.
- **Uploading the previous version again.** `-rp` takes the second-to-last version and calls
  `copy_object` with `CopySource={"Bucket", "Key", "VersionId"}` onto the same key. S3 copies it on
  the server side (nothing is downloaded), keeps its Content-Type, and stores it as a new latest
  version, so all older versions stay and the step can be undone. `copy_object` works for objects
  up to 5 GiB. With fewer than 2 versions the command stops with an error.
- **Going back to any version.** `-rbt VERSION_ID` does the same `copy_object` for a version id
  chosen from the `-ver` list. `rollback_to_version()` first checks that the id belongs to this key
  and is not already the latest version, so a typo gives a clear error instead of an AWS one.
- **Deleting old versions.** `object old-versions` lists the versions of every key it gets with
  `list_object_versions()`, picks the ones created before the cutoff with `select_old_versions()`
  and deletes each with `delete_object(Bucket, Key, VersionId=...)`. With a `VersionId` the version
  is removed **for good**: no delete marker is added and it can't be restored, which is why the
  command asks first and has `--dry-run`. This needs the `s3:DeleteObjectVersion` permission.
  - The cutoff is "6 calendar months ago" from `months_ago()` (2026-10-19 → 2026-04-19; if the
    day doesn't exist, the last day of the month: 08-31 → 02-28), using only the standard library.
  - The latest version is never deleted, even if it is older than 6 months, so the file itself
    stays and only its old history goes. In a bucket without versioning each object has one `null`
    version, which is always the latest, so nothing is deleted there.
  - Delete markers are not versions with content (see above), so they are left alone.
  - A lifecycle rule with `NoncurrentVersionExpiration` could do the same automatically, but it
    counts days from when a version *stopped* being the latest, not from its creation date.

### Organizing files by extension

`bucket organize NAME -ext` calls `organize_by_extension()`, which moves `image.jpg` to
`jpg/image.jpg`, `demo.csv` to `csv/demo.csv` and so on, and returns a `Counter` with the number of
moved files per extension. The CLI prints it sorted by extension, one line each (`csv - 4`).

- **S3 has no folders and no "move".** A folder is only a key prefix (`csv/`), so the console shows
  `csv/` as soon as one key starts with it. A move is two requests: `copy_object` to the new key
  (done inside S3, nothing is downloaded, the Content-Type is kept, works up to 5 GiB) and then
  `delete_object` on the old key.
- **Only the bucket root.** `list_objects_v2` is called with `Delimiter="/"`, so S3 returns only
  root-level keys in `Contents` and groups everything inside folders under `CommonPrefixes`. Files
  that are already in a folder are not touched, so running the command again changes nothing.
  All keys are listed first (with a paginator, so more than 1000 objects work) and moved afterwards.
- **Folder name.** `extension_folder()` takes the last extension in lowercase without the dot
  (`Photo.JPG` → `jpg`, `archive.tar.gz` → `gz`). Files without an extension (`README`, `.env`) are
  skipped and not counted, unless `--unknown` is given: then they are moved to `unknown/` and
  counted as `unknown - N` (like the Catch UP 2 script does).
- If the target key already exists it is overwritten. In a versioned bucket the old key only gets a
  delete marker, so its versions are still there.

### File type validation

`download_file_and_upload_to_s3()` always, and `object upload --validate-mime` on request, only
accept `.bmp`, `.jpg`, `.jpeg`, `.png`, `.webp` and `.mp4` (the check is in `validate_media_type()`).
The URL and the server's `Content-Type` header can both be wrong (for example an error page served
as `image/jpeg`), so the type is detected from the downloaded bytes themselves. python-magic reads
the first bytes of the file (the "magic numbers", e.g. every PNG starts with `\x89PNG`) and returns
a MIME type such as `image/png`. Then:

1. If the MIME type is not one of `image/bmp`, `image/jpeg`, `image/png`, `image/webp`, `video/mp4`,
   the upload is rejected before anything is sent to S3.
2. If the key has no extension (e.g. `https://picsum.photos/400`), the right one is added: `400.jpg`.
3. If the key has an extension that doesn't match the content (a JPEG saved as `photo.png`), the
   upload is rejected.
4. The detected MIME type is stored as the object's `Content-Type`, so browsers display it correctly.

### Bucket policies vs object ACLs

There are two ways to make objects public:

- A **bucket policy** is a JSON document attached to the bucket. The one this tool generates
  allows everyone (`"Principal": "*"`) to read (`"s3:GetObject"`) all objects
  (`"arn:aws:s3:::BUCKET/*"`), or with `--prefix` only objects in some folders
  (`"arn:aws:s3:::BUCKET/dev/*"`, `"arn:aws:s3:::BUCKET/test/*"`). This is the method AWS recommends.
- An **object ACL** is an older, per-object setting such as `public-read`. New buckets have ACLs
  disabled, so this only works on buckets created with `--enable-acl`
  (`ObjectOwnership=ObjectWriter`).

Since 2023, new buckets also have **Block Public Access** turned on, and AWS rejects any public
policy or ACL with `AccessDenied` while it is on. That is why `policy create` alone fails on a new
bucket and `policy set-public` and `policy ensure` first turn Block Public Access off. If it is also enabled at the
account level (S3 console → *Block Public Access settings for this account*), it must be turned off
there as well.

`policy create-multiple` applies the lecture's "multiple" policy. It has two statements, because
bucket actions and object actions need different resources: `s3:ListBucketVersions` on
`arn:aws:s3:::BUCKET`, and `s3:GetObject`, `s3:GetObjectAcl`, `s3:PutObjectAcl`, `s3:DeleteObject`
on `arn:aws:s3:::BUCKET/*`. With `"Principal": "*"` this means anyone on the internet can delete the
files, so the command asks for confirmation and is only meant for test buckets.

### Static website hosting

S3 can serve a bucket as a website. Turning it on (`put_bucket_website`) gives the bucket a second
address, the **website endpoint**:

```text
http://BUCKET.s3-website-us-east-1.amazonaws.com     older regions use a dash
http://BUCKET.s3-website.eu-central-1.amazonaws.com  newer regions use a dot
```

The normal (REST) address `https://BUCKET.s3.amazonaws.com/index.html` only returns single files.
The website endpoint returns the **index document** (`index.html`) for `/` and for every folder,
and an optional **error document** for keys that do not exist. It only supports HTTP; for HTTPS
and a custom domain, CloudFront is put in front of the bucket.

The website endpoint can't send credentials, so the files must be public. `host deploy` therefore
does the same steps as the lecture, in this order:

1. create the bucket if it is missing (`ensure_bucket`)
2. turn off Block Public Access (`disable_block_public_access`)
3. apply the public-read policy for the whole bucket (`create_bucket_policy`); this replaces an
   existing bucket policy, so don't deploy a website to a bucket with private files
4. turn on website hosting (`set_bucket_website_policy`)
5. upload the files (`static_web_page_file`) and print the URL for the bucket's real region
   (`get_bucket_location`; AWS answers `None` for us-east-1)

The path is checked first, so nothing is changed in AWS if there is no `index.html`.

**Content-Type.** The browser decides what to do with a file by its `Content-Type`. An HTML page
sent as `binary/octet-stream` is downloaded instead of shown, and a JavaScript module sent as
`text/plain` is refused, so a React app stays blank. For web files the extension is more reliable
than python-magic, which only sees "text" in CSS and JS. `website_content_type()` uses the
extension (`mimetypes` plus a small table for `.js`, `.css`, `.svg`, `.woff2`, ...) and only asks
python-magic for unknown extensions. Text types get `; charset=utf-8`, so Georgian text displays
correctly.

**Cache-Control.** HTML files are sent with `no-cache` (the browser checks for a new version every
time), so a new deploy shows up right away. Other files are cached for a day; Vite puts a hash in
their names (`index-a1b2c3.js`), so a new build gets new names anyway.

**React.** A React app is plain files after `npm run build`: an `index.html`, and JS / CSS in
`assets/`. The CLI uploads the `dist/` folder with its subfolders (`collect_site_files` keeps the
paths, skips hidden files like `.DS_Store`). `vite.config.js` uses `base: "./"`, so the asset paths
are relative and the app also works under a folder (`host upload --prefix`). With `--spa` the error
document is `index.html` too, so a path like `/about` loads the app instead of S3's 404 page (S3
still answers with status 404 then; CloudFront can turn that into 200).

**My own arguments.** `--error-document error.html` sets S3's `ErrorDocument`, so a missing page
shows my own 404 page instead of S3's XML error. When a single `index.html` is deployed, the error
page next to it is uploaded too (an error page in a subfolder, like `pages/404.html`, keeps that key).
The file is checked before anything is changed in AWS. `--spa` and `--error-document` can't be used
together, because both set the same `ErrorDocument`. `--open` uses `typer.launch()`, which opens the
URL with the system's default browser. `host delete` is the opposite of `host deploy`: it calls
`delete_bucket_website`, and with `--purge` deletes every object. It does not remove the public-read
policy or the bucket, so without `--purge` the files are still public through the normal S3 URL.

**One command: `python main.py host BUCKET --source FOLDER`.** `main.py` adds `src/` to the import
path and calls the same `main()` as the `s3-manager` command (the dependencies still come from the
Poetry environment, so run it with `poetry run python main.py`). `host` is a Typer group, so
normally its first word must be a subcommand. The group uses its own Click class,
`DefaultDeployGroup`: when the first word is not a subcommand (and not an option like `--help`),
it puts `deploy` in front, so `host my-bucket --source site/` becomes
`host deploy my-bucket --source site/`. `host config/upload/status/delete` work as before; only a
bucket named exactly like a subcommand needs `host deploy` written out. `--source` / `-s` is the
same as the PATH argument; passing both or neither stops before any AWS call.

### Object detection with AWS Lambda

```text
detect image ──upload cat.jpg──> S3 bucket ──"ObjectCreated" event──> Lambda: object_detection.py
                                    ^                                        │ download cat.jpg
                                    │                                        │ POST to API Ninjas
detect image <──reads cat.json──────┴──────────── put_object cat.json <──────┘
```

**The function** (`aws_lambda/object_detection.py`) is the lecture's `lambda_1.py` with the bugs
above fixed. It receives an S3 event with one record per new object, downloads the image into
memory (`io.BytesIO`), sends it to the API and saves the answer as `<name>.json` in the same bucket.
It only uses the standard library, boto3 and urllib3, which the Lambda Python runtime already has,
so the deployment package is one file and no layer is needed. The S3 client and the HTTP pool are
created outside the handler, so Lambda reuses them while the container is warm.

**Providers.** `PROVIDER=api-ninjas` (default) sends the image as a form upload with the
`X-Api-Key` header. Hugging Face needs a bank card now even for the free tier, so it's only an
option (`--provider huggingface`, `HF_API_TOKEN`). Both answers are turned into one format by
`normalize_detections()`: API Ninjas sends the confidence as a string and the box as `x1..y2`,
Hugging Face sends `score` and `xmin..ymax`.

**`detect deploy`** does in code what the lecture does in the console:

1. zip the handler file (`build_lambda_zip`, in memory, the file at the top of the zip)
2. create the function (`create_function`, runtime `python3.13`, handler
   `object_detection.lambda_handler`, timeout 30 s), or update its code and settings if it exists.
   It waits with the `function_active_v2` / `function_updated_v2` waiters, because Lambda refuses
   changes while the previous one is still running.
   The function is created in the **bucket's region**, because S3 can only call functions there.
3. the role: AWS Academy accounts can't create IAM roles, but each has `LabRole`, so its ARN is
   built from the account id (`sts.get_caller_identity`). Use `--role-arn` or `LAMBDA_ROLE_ARN`
   for another role (it needs S3 read/write and CloudWatch Logs permissions).
4. `add_permission`: allow `s3.amazonaws.com` to invoke the function, only for this bucket
   (`SourceArn`) and this account (`SourceAccount`). This must come before the trigger, because S3
   tests the permission when the trigger is saved.
5. the trigger (`put_bucket_notification_configuration`): one `s3:ObjectCreated:*` rule per
   extension (`.jpg`, `.jpeg`, `.png` and upper case, because a filter allows one suffix and is
   case-sensitive). The function writes `.json` into the same bucket, and a trigger on every
   object would call it again for its own result, forever. The suffix filter prevents that.
   This call replaces all notifications of a bucket, so the existing ones are read first and kept.

The API key is copied from `.env` into the function's environment variables. Anyone who can open the
function in the Lambda console can see it, which is fine for a free key in a lab account; for real
projects it would go into Secrets Manager.

**`detect image`** deletes an old `cat.json` first (otherwise the old result would be read at
once), uploads the image with `put_object` (type checked with python-magic, so a renamed file is
rejected before it reaches Lambda), then polls `head_object` every 2 seconds until `cat.json`
exists, and prints the objects above `--min-confidence`. If no result appears within `--timeout`,
the function's logs are in CloudWatch (Lambda console → the function → *Monitor* → *View
CloudWatch logs*).

### Organizing files with AWS Lambda

```text
upload demo.csv ──> S3 bucket ──"ObjectCreated" event──> Lambda: organize_by_extension.py
                       ^   ^                                   │ copy_object demo.csv -> csv/demo.csv
                       │   └────────── delete_object demo.csv <┤
                       └─ "ObjectCreated" for csv/demo.csv ────┘ (key has "/": skipped)
```

**The function** (`aws_lambda/organize_by_extension.py`) gets one record per new object, decodes
the key (`unquote_plus`, like the detection function), and moves `demo.csv` to `csv/demo.csv`. S3
has no move, so it is `copy_object` (inside S3, nothing is downloaded) and `delete_object`. The
folder is the extension in lower case, so `photo.JPG` and `photo.jpg` both go to `jpg/`. Files
without an extension stay in place, or go to `unknown/` when the function has `MOVE_UNKNOWN=true`
(`organize deploy --unknown`). Only the standard library and boto3 are used, so it is one file.

**No endless loop.** The trigger has no filter, because every file must be moved. The copy is a
new object as well, so S3 calls the function a second time for `csv/demo.csv`. Keys that already
contain a `/` are skipped, so the second call does nothing and there is no third one. (The
detection function solves the same problem with a suffix filter, which is not possible here.)

**`organize deploy`** reuses the detection deploy code (zip, create or update the function with
the `LabRole` role in the bucket's region, `add_permission` for S3, then the trigger); only the
handler (`organize_by_extension.lambda_handler`) and the trigger differ. The trigger is one
`s3:ObjectCreated:*` rule without a filter, added to the bucket's other notifications.

**Why a different bucket than `detect`.** S3 refuses two Lambda triggers on one bucket whose
event and prefix / suffix filters overlap (`Configurations overlap`), and a trigger without filter
overlaps with everything. Even without that rule, the organizer would move the `.json` results to
`json/` and every moved image would be detected again. So `organize deploy` checks the bucket first
and stops with a message if `detect deploy` was used on it.

### Image analysis with AWS Lambda

```text
upload sample.jpg ──> S3 bucket ──"s3:ObjectCreated:*" (.jpg/.jpeg/.png)──> Lambda: image_analysis.py
                         ^                                                   │ read_image(): the image as bytes
                         │                                                   │ in parallel (ThreadPoolExecutor):
                         │                                                   ├─ POST /v1/imageclassification
                         │                                                   ├─ POST /v1/objectdetection
                         │                                                   ├─ GET  /v1/celebrity?name=sample
                         │                                                   └─ POST /v1/imagetotext
                         └──── put_object json/{api_type}_sample.json (x4) <─┘
```

This is the lecture's `lambda_1.py`, adapted for the assignment: the Hugging Face provider is gone,
and instead of one call to object detection the image goes to four API Ninjas endpoints (same free
key, header `X-Api-Key`). Each answer is saved separately:

| API type | Endpoint | Request | Saved as (for `sample.jpg`) |
|---|---|---|---|
| `classification` | `https://api.api-ninjas.com/v1/imageclassification` | POST, multipart field `image` | `json/classification_sample.json` |
| `objectdetection` | `https://api.api-ninjas.com/v1/objectdetection` | POST, multipart field `image` | `json/objectdetection_sample.json` |
| `celebrity` | `https://api.api-ninjas.com/v1/celebrity` | GET `?name=` from the file name | `json/celebrity_sample.json` |
| `ocr` | `https://api.api-ninjas.com/v1/imagetotext` | POST, multipart field `image` | `json/ocr_sample.json` |

**Two endpoints don't work the way the assignment assumes**, and I checked their docs:

- **Celebrity** has no image input. It is a search by `name` (and net worth, height, nationality),
  so the function can't recognise a face. It uses the image's file name as the name instead:
  `michael_jordan.jpg` → `GET /v1/celebrity?name=michael jordan` (`_`, `-` and spaces become one
  space). For `sample.jpg` the answer is `[]` (no celebrity called "sample"), which is still saved,
  so `json/celebrity_sample.json` always exists.
- **Image Classification** has no documentation page on api-ninjas.com any more (the page answers
  404). The function still calls `/v1/imageclassification`; if the endpoint is gone, its file contains
  the error, e.g. `{"error": "...", "status": 404}`. `analyze local sample.jpg` shows at once which
  endpoints answer. `--apis` removes one without changing code.

**Reading the image as a byte stream.** `read_image()` downloads the object with
`download_fileobj` into an `io.BytesIO` (like the lecture) and returns its bytes, so it is read once
and sent to every endpoint. The multipart field is `image` with the real file name, so urllib3 sends
`Content-Type: image/jpeg` or `image/png`.

**Naming.** `json/{api_type}_{image_name}.json`, where `image_name` is the file name without the
extension. An image in a folder keeps the folder after `json/` (`holiday/cat.jpg` →
`json/holiday/ocr_cat.json`), so two `cat.jpg` in different folders don't overwrite each other.

**One error doesn't lose the other results.** A non-200 answer is saved as `{"error", "status"}`;
an exception (timeout, an answer that is not JSON) is saved as `{"error": "TimeoutError: ..."}`, and
the other three files are still written. A missing `API_NINJAS_KEY` gives an error file for each type
without sending any request.

**In parallel, timeout 60 s.** The four calls run at the same time in a `ThreadPoolExecutor`
(urllib3's `PoolManager` is thread-safe), so the function takes about as long as the slowest API.
Each request has a 20 s timeout and the function 60 s (`deploy_detection_lambda(timeout=60)`; the
detect function keeps 30 s).

**No endless loop.** The trigger is the same as for `detect`: `s3:ObjectCreated:*` with one suffix
filter per image extension (`.jpg`, `.jpeg`, `.png` and upper case), ids `image-analysis-jpg`, ...
The results are `.json`, so they never call the function again. The handler also skips images under
`json/`.

**Settings** (Lambda environment variables, set by `analyze deploy`): `API_NINJAS_KEY`,
`API_TYPES` (`--apis`, default all four) and `RESULT_BUCKET` (`--result-bucket`, the "designated
bucket" of the assignment; empty = the image's bucket). LabRole may write to any of your buckets; with
your own role it needs `s3:PutObject` on the result bucket. `analyze image` reads `API_TYPES` and
`RESULT_BUCKET` back from the function (`get_function_configuration`), so it waits for exactly the
files the function writes.

**Why another bucket again.** The trigger uses the same suffixes as `detect`, so S3 would refuse
it (`Configurations overlap`), and the organizer's trigger has no filter at all. `analyze deploy`
checks the bucket first and stops with a message if `detect deploy` or `organize deploy` was used
on it.

**Free tier limits.** Images must be JPEG or PNG; OCR takes at most 200 KB on the free plan,
object detection less than 2000 × 2000 pixels. A bigger image gets an error file for that API
only.

### Running a Lambda function from the AWS console

The assignment's first part is to run the lecture's `lambda_1.py` from the console (the CLI's
`detect deploy` does the same steps in code):

1. Lambda console → *Create function* → *Author from scratch*, name `lambda-1`, runtime
   *Python 3.13*. Under *Change default execution role* pick *Use an existing role* → **LabRole**.
2. In *Code*, replace `lambda_function.py` with the content of `lambda_1.py` and click *Deploy*.
   The handler setting must stay `lambda_function.lambda_handler` (file name . function name).
3. *Configuration* → *Environment variables*: `API_NINJAS_KEY` = your key from
   [api-ninjas.com](https://api-ninjas.com).
4. *Configuration* → *General configuration* → *Edit*: timeout **30 s**. The default is 3 s, which
   is often too short for downloading the image and calling the API.
5. *Add trigger* → S3 → your bucket, event *All object create events*, suffix `.jpg`. (Without a
   suffix the function also runs for its own `.json` result; the lecture code skips `.json` keys
   for that reason.)
6. Upload a `.jpg` to the bucket (S3 console or `s3-manager object upload photo.jpg BUCKET`). After
   a few seconds `photo.json` appears next to it: that is the ML model's answer.
7. Logs: *Monitor* → *View CloudWatch logs*. The lecture code prints the event, the key and the
   result, so everything shows up there.

Without uploading anything, the *Test* tab can call the function with a fake S3 event: paste
`aws_lambda/events/s3_put_image.json` and change the bucket name and key to an image that is already
in your bucket. For the organizer the same works with `aws_lambda/organize_by_extension.py`
(handler `lambda_function.lambda_handler` if pasted into `lambda_function.py`), a trigger without
suffix, and `aws_lambda/events/s3_put_csv.json`.

For the submission: the image (`photo.jpg`) and the model's answer (`photo.json`, download it from
the bucket, or use `detect image BUCKET photo.jpg --output photo.json`).

The image analysis function works the same way from the console:

1. *Create function* → name `image-analysis`, runtime *Python 3.13*, role **LabRole**.
2. Paste `aws_lambda/image_analysis.py` into `lambda_function.py` and click *Deploy*
   (handler `lambda_function.lambda_handler`).
3. *Environment variables*: `API_NINJAS_KEY` = your key. Optional: `API_TYPES`
   (e.g. `objectdetection,ocr`) and `RESULT_BUCKET`.
4. *General configuration* → timeout **60 s**.
5. *Add trigger* → S3 → your bucket, *All object create events* (`s3:ObjectCreated:*`), suffix
   `.jpg`. Add a second trigger with `.png` if you want PNGs too.
6. Upload `sample.jpg`. A few seconds later the bucket has `json/classification_sample.json`,
   `json/objectdetection_sample.json`, `json/celebrity_sample.json` and `json/ocr_sample.json`.

The *Test* tab works with `aws_lambda/events/s3_put_sample.json` (key `sample.jpg`; change the
bucket name to yours and upload `sample.jpg` first).

For the submission: the image and the four JSON files (`analyze image BUCKET sample.jpg
--output-dir results` puts them into `results/json/`).

### Server-less form (Lecture 6, Project 1)

```text
browser ──GET /──▶ API Gateway (SubmitFormAPI, stage prod) ──▶ showForm       → the form page
browser ──POST /─▶ API Gateway                             ──▶ serverlessForm → DynamoDB serverlessFORM-prod
```

The [Serverless Framework](https://www.serverless.com/framework/docs) reads
`serverless/project_1_form/serverless.yml`, turns it into a CloudFormation stack and deploys it. One
`serverless deploy` creates:

- two Lambda functions from `handler.py`: `serverlessForm` (the lecture's `lambda_handler`) and
  `showForm`, both with the role **LabRole**
- the REST API `SubmitFormAPI`, stage `prod`, with Lambda proxy integration (the request ends up in
  `event`, like ticking *Use Lambda Proxy Integration* in the console), `POST /` with CORS (an
  `OPTIONS` method is added for the browser's preflight request) and `GET /`
- the DynamoDB table `serverlessFORM-prod`, partition key `id` (String), 1 read / 1 write capacity
  unit (free tier)
- the environment variable `DYNAMO_DB_TABLE`, so the code knows the table name

Deploy and try it (the user's AWS credentials come from `~/.aws/credentials`, like the AWS CLI; in
AWS Academy copy them from *AWS Details* → *AWS CLI*):

```bash
cd serverless
npm install                       # installs Serverless Framework v3 into serverless/node_modules
npm run deploy:form               # = cd project_1_form && serverless deploy
npm run deploy:form -- --region us-west-2   # another region; --stage dev for a second copy
```

The output ends with the two endpoints. Open the `GET` URL in the browser, fill in the form and
click *Submit*: "Form submitted!" appears, and the item is in DynamoDB console → *Tables* →
`serverlessFORM-prod` → *Explore table items*. Without a browser:

```bash
curl -X POST https://abc123.execute-api.us-east-1.amazonaws.com/prod/ \
  -H 'Content-Type: application/json' \
  -d '{"name": "Beka", "email": "beka@example.com", "phone": "555", "address": "Tbilisi",
       "programming_languages": "Python", "tools": "AWS"}'
# {"message": "Data received Successfully", "id": "6f1c..."}
curl -X POST https://abc123.execute-api.us-east-1.amazonaws.com/prod/ -d '{"name": "Beka"}'
# {"message": "Missing or empty fields", "fields": ["email", "phone", "address", ...]}   (400)
```

`cd project_1_form && ../node_modules/.bin/serverless invoke -f serverlessForm -p events/post_form.json`
calls the deployed function with a sample API Gateway event, and `serverless logs -f serverlessForm`
shows its CloudWatch logs.

**Why `GET /`?** The API URL only exists after the deploy, so in the lecture it had to be copied
into `form.js` by hand. `show_form()` returns `static-web/index.html` with
`window.FORM_API_URL = "https://<api-id>.execute-api.<region>.amazonaws.com/prod/"` written in
(built from `event["requestContext"]`) and `form.js` inlined. The page then posts to the API it was
loaded from, so nothing has to be edited.

The lecture's other ways to host the page still work, but then the URL has to go into
`static-web/js/config.js` (`window.FORM_API_URL = "<the POST endpoint>"`):

```bash
cd serverless/project_1_form/static-web && python -m http.server          # version 1: http://localhost:8000
poetry run s3-manager host deploy beka-form-2026 serverless/project_1_form/static-web   # version 2: my S3 CLI
```

The page is then on another origin than the API, which is why `POST /` has CORS on and the Lambda
answers with `Access-Control-Allow-Origin: *`.

Changes compared with the lecture code:

| Lecture | Here |
|---|---|
| DynamoDB table created by hand, the `resources` block in `serverless.yml` commented out (and its indentation broken: `Properties` under `Type`) | `resources.Resources.FormTable` creates the table, the name goes into `DYNAMO_DB_TABLE` |
| API Gateway created by hand: new API, POST method, *Enable CORS*, *Deploy API* to `prod` | `events: - http: {path: /, method: post, cors: true}`, `apiName: SubmitFormAPI`, `stage: prod` |
| API URL pasted into `form.js` | `GET /` serves the page with the URL filled in; `js/config.js` for other hosting |
| LabRole ARN, region and table name copied into `configuration.json`, keys into `credentials.json` | `arn:aws:iam::${aws:accountId}:role/LabRole` filled in by Serverless, `--region` / `--stage` options, keys only in `~/.aws/credentials` (never in the project) |
| always `200 "Data received Successfully"`, also when saving failed | `400` for a body that is not JSON or missing / empty fields (with their names), `500` when DynamoDB fails, `200` with the new `id` |
| `KeyError` crash for a missing field | checked before saving |
| `python3.9` (deprecated by Lambda), `datetime.utcnow()` (deprecated), `uuid1` | `python3.12`, `datetime.now(timezone.utc)`, `uuid4` |
| `const URL = ...` in `form.js` hides the browser's `URL` class | `API_URL`, the error message from the API is shown, the form is reset after sending |

`provider.iam.role` matters in AWS Academy: by default Serverless creates an IAM role for the
functions, but Learner Lab accounts are not allowed to create roles. With `iam.role` set, no role is
created and every function uses LabRole. `npm run remove:form` deletes the whole stack, the table
and its items included.

### Image and video analysis with Rekognition (Lecture 6, Project 2)

```text
.jpeg .jpg .png → S3 → startProcessingMedia → Rekognition DetectLabels ───────────────────────▶ DynamoDB
.mp4            → S3 → startProcessingMedia → Rekognition StartLabelDetection
                                              … video analysed … → SNS → handleLabelDetection ─▶ DynamoDB
```

`serverless/project_2_rekognition/serverless.yml` creates the bucket
`rekognition-media-<account-id>-dev` with four triggers (one per suffix: `.mp4`, `.jpeg`, `.jpg`,
`.png`, because an S3 rule has only one suffix), the two functions, the SNS topic
`AmazonRekognition-rekognition-dev` with `handleLabelDetection` subscribed to it, and the DynamoDB
table `rekognitionAnalyzeDB-dev`.

Images are fast: `DetectLabels` answers right away and the 10 most confident labels are saved.
Videos take longer, so `StartLabelDetection` only starts a job and gets the SNS topic and a role
(`REKOGNITION_ROLE_ARN`, LabRole) that Rekognition uses to publish "job done" to it. The second
function then reads every page of results with `GetLabelDetection`.

```bash
cd serverless && npm run deploy:rekognition
cd .. && poetry run s3-manager object upload ./photo.jpg rekognition-media-<account-id>-dev
# a free video: https://pixabay.com/videos/  (short .mp4 files are analysed in about a minute)
poetry run s3-manager object upload ./video.mp4 rekognition-media-<account-id>-dev
```

The full bucket name is shown by `cd project_2_rekognition && ../node_modules/.bin/serverless info
--verbose` (stack output `MediaBucketName`); the account ID alone by `aws sts get-caller-identity`. Results:
DynamoDB console → `rekognitionAnalyzeDB-dev` → *Explore table items*. An image item looks like
`{id, mediaType: "Image", mediaName, mediaBucket, createdAt, Labels: [{Name: "Cat", Confidence: 99.5,
Instances, Parents, ...}], LabelModelVersion}`. A video item has `VideoMetadata` (duration, frame
rate) and one entry per label: `{Name: "Dog", Confidence: 95.5, Occurrences: 3, FirstSeenMs: 0,
LastSeenMs: 2000}`. Logs: `cd project_2_rekognition && ../node_modules/.bin/serverless logs -f
startProcessingMedia` (or `handleLabelDetection`).

Changes compared with the lecture code:

| Lecture | Here |
|---|---|
| a video's labels saved as they come: one entry per label **per moment**, with bounding boxes | `summarize_video_labels()`: one entry per label name (highest confidence, occurrences, first / last time). The raw list easily goes over DynamoDB's **400 KB item limit**, and then `put_item` fails |
| floats saved as strings (`"99.5"`) | `Decimal`, so they stay numbers in DynamoDB |
| extension taken from the still URL-encoded key, upper case (`.JPG`) ignored, `.jpg` not handled | key decoded first, extension lower-cased, `.jpg` added (trigger and code) |
| a failed video job crashes the second function | only `SUCCEEDED` jobs are read, other statuses are logged |
| the last page's `NextToken` saved in the item | removed |
| LabRole ARN and a hand-picked global bucket name in `configuration.json` | `${aws:accountId}` in the role ARN and the bucket name |
| SNS topic `willNotifyWhenRekognitionDone` | `AmazonRekognition-rekognition-dev`: Rekognition's service-role policy only allows topics starting with `AmazonRekognition` |
| `python3.9`, `uuid1`, a new client for every call | `python3.12`, `uuid4`, clients created once per container |

**The anti-pattern from the lecture** (recursive, "run-away" Lambda functions): a function that
writes into the same bucket that triggers it calls itself again for its own output, in an endless
loop. Here nothing is ever written back to the bucket, only to DynamoDB, so an upload runs the
function exactly once. (The Lecture 5 functions above avoid it differently: `detect` only triggers
on image suffixes and saves `.json`, `organize` skips keys that are already in a folder.)

To remove it, empty the bucket first (CloudFormation can't delete a bucket with files in it):

```bash
aws s3 rm s3://rekognition-media-<account-id>-dev --recursive
cd serverless && npm run remove:rekognition
```

### Hugging Face image upload (Lecture 8)

```text
browser ──GET /──▶ API Gateway ──▶ showForm ──▶ upload page (HTML + CSS + JS, API URL + model list written in)

browser ──POST / {model, fileName, image: base64}──▶ API Gateway ──▶ uploadImage (lambda_handler)
                                                                      ├─▶ S3        uploads/<id>/<file name>
                                                                      ├─▶ Hugging Face Inference API (<model>)
                                                                      │   or API Ninjas object detection
                                                                      └─▶ DynamoDB  hfImageResults-prod
browser ◀── {id, model, provider, imageKey, result} ──────────────────┘
```

`serverless/project_3_hf_upload/serverless.yml` creates the REST API `HuggingFaceUploadAPI` (stage
`prod`, `GET /` and `POST /`, CORS on), the two functions (LabRole, Python 3.12, timeout 29 s because
API Gateway gives up after 29 s), the DynamoDB table `hfImageResults-prod` and the private bucket
`hf-image-uploads-<account-id>-prod` (Block Public Access on). The keys come from
`serverless/project_3_hf_upload/.env` (`useDotenv: true`). Both are optional at deploy time; a model
whose key is missing answers with a clear 500, so the page also works with only one of them:

```bash
cd serverless/project_3_hf_upload
cp .env.example .env
# HF_API_TOKEN=hf_...      huggingface.co → Settings → Access Tokens, "Read"
# API_NINJAS_KEY=...       api-ninjas.com → My Account (the same key as for detect / analyze)
cd .. && npm install && npm run deploy:hf
```

Open the `GET` URL from the deploy output, choose an image (drop it on the box or click it), pick a
model and press **Submit**. The page shows the labels with their scores, the DynamoDB record id, the
S3 key and the raw JSON.

**How the image travels.** The page reads the file with `FileReader.readAsDataURL` and sends JSON
with the image as base64. That way API Gateway needs no binary media types setup, and the Lambda gets
the bytes with `base64.b64decode`. Base64 makes the data 4/3 bigger and a synchronous Lambda call is
limited to 6 MB, so images are limited to **4 MB** (checked in the page and again in the Lambda).

**Models.** `MODELS` in `handler.py` (the Hugging Face models in `HF_MODELS` plus API Ninjas) is the
only list: `show_form` writes it into the page for the dropdown and `lambda_handler` refuses any
other model, so nobody can make the function call an arbitrary model with my token. To offer a new
Hugging Face model, add it to `HF_MODELS` and deploy again.

| Model | Task | Answer |
|---|---|---|
| `facebook/detr-resnet-50` | object detection (the lecturer's model) | `[{label, score, box}]` |
| `google/vit-base-patch16-224` | image classification | `[{label, score}]` |
| `microsoft/resnet-50` | image classification | `[{label, score}]` |
| `Falconsai/nsfw_image_detection` | safe / NSFW check | `[{label: "normal" / "nsfw", score}]` |
| `api-ninjas/objectdetection` | object detection on API Ninjas (the lecturer's other provider) | `[{label, confidence: "0.97", bounding_box}]` |

**Why API Ninjas too.** Hugging Face's Inference Providers only give free accounts a small monthly
credit. When it is used up, every Hugging Face model answers `402` ("Purchase pre-paid credits to
continue using Inference Providers"). The lecturer's `lambda_function.py` already had API Ninjas as
the other `PROVIDER`; here it is one more choice in the dropdown, so the whole pipeline (S3,
DynamoDB, the page) keeps working without paying. A 402 is still saved (`status: "error"`,
`providerStatus: 402`), and the page says to pick API Ninjas or wait for the monthly reset.

**What is saved.** The image is saved before the model is called, and a DynamoDB item is written
for every accepted upload, also when the model fails (`status: "error"`, the error in `result`,
the page shows a 502 with the reason). An item looks like `{id, model, provider: "Hugging Face",
bucket, imageKey, fileName, contentType, status: "ok", providerStatus: 200, result: [{label: "tabby,
tabby cat", score: 0.93}], resultRaw, createdAt, updatedAt}`. Scores are stored as `Decimal` because boto3 refuses `float` for DynamoDB (the lecturer's
`json.loads(..., parse_float=Decimal)` trick); `resultRaw` keeps the exact JSON text.

**Checking it in the console:** S3 → `hf-image-uploads-<account-id>-prod` → `uploads/<id>/`;
DynamoDB → `hfImageResults-prod` → *Explore table items*; CloudWatch → log group
`/aws/lambda/hf-image-upload-prod-uploadImage`, or `cd project_3_hf_upload &&
../node_modules/.bin/serverless logs -f uploadImage`. Without the browser:
`../node_modules/.bin/serverless invoke -f uploadImage -p events/post_upload.json` (a 1×1 PNG; it
gets a real answer from Hugging Face, or the 402 when the credits are used up).

Changes compared with the lecture code:

| Lecture (`lecture_8/lambda_function.py`) | Here |
|---|---|
| triggered by an S3 upload, the image is downloaded again with `download_fileobj` | triggered by the form through API Gateway; the Lambda gets the bytes and uploads them itself, so the function is not run again by its own upload (no run-away loop) |
| one fixed model (`facebook/detr-resnet-50`), the provider fixed by the `PROVIDER` variable | the user picks a model in the page (4 Hugging Face models or API Ninjas); `query_image()` routes it, the Lambda only accepts models in `MODELS` |
| a token as the default value of `HF_API_TOKEN` in the code | no default; the token comes from `.env` (not committed), a missing token is a clear 500 |
| `Content-Type: image/jpeg` for every file | the real type, found from the file's first bytes (python-magic needs libmagic, which Lambda doesn't have) |
| no file checks | model, base64, size and image type checked before anything is saved (400 with the reasons) |
| `datetime.utcnow()` (deprecated), `uuid1` (contains the MAC address) | `datetime.now(timezone.utc)`, `uuid4` |
| a Hugging Face error is saved as if it were a result | `status: "ok"` / `"error"` in the item, 502 to the page |
| DynamoDB table and bucket made by hand | created by `serverless.yml` |

The token ends up as a plain Lambda environment variable, which is fine for the lab. In production I
would put it in SSM Parameter Store or Secrets Manager and read it at start-up.

To remove it, empty the bucket first (CloudFormation can't delete a bucket with files in it):

```bash
aws s3 rm s3://hf-image-uploads-<account-id>-prod --recursive
cd serverless && npm run remove:hf
```

### myauto.ge photos → Rekognition (Lecture 8, optional)

```mermaid
flowchart LR
  subgraph PC["Your computer"]
    CLI["myauto_manager.py<br/>argparse + requests + boto3"]
    DIR["downloaded_images/CAR_ID/*.jpg"]
  end
  subgraph WEB["myauto.ge"]
    API["api2.myauto.ge<br/>/ka/products"]
    IMG["static.my.ge<br/>car photos"]
  end
  subgraph AWS["AWS (serverless.yml, LabRole)"]
    S3[("S3 bucket<br/>myauto-images-ACCOUNT-dev")]
    L["Lambda<br/>startProcessingMedia"]
    R["Rekognition<br/>DetectLabels + DetectText"]
    D[("DynamoDB<br/>rekognitionAnalysesDB")]
  end
  CLI -- "1. listing JSON" --> API
  CLI -- "2. photos" --> IMG
  CLI -- "3. one folder per car" --> DIR
  DIR -- "4. upload (recursive)" --> S3
  S3 -- "5. ObjectCreated .jpg/.jpeg/.png" --> L
  L -- "6. analyse" --> R
  L -- "7. put_item" --> D
  CLI -. "8. results" .-> D
```

The structural diagram for the assignment is
`serverless/project_4_myauto_rekognition/diagram.drawio` (open it in [draw.io](https://app.diagrams.net)
or the VS Code *Draw.io Integration* extension; *File → Export as → PNG* gives the picture). It also
shows CloudFormation, CloudWatch Logs and the `LabRole` role. The Mermaid copy above renders on GitHub.

**The four tasks and where they are:**

| Task | Where |
|---|---|
| 1. argparse CLI that connects to my bucket and uploads the images recursively | `myauto_manager.py upload` → `upload_to_s3()` (walks every subfolder with `rglob`) |
| 2. download images from myauto.ge with my own parameters | `myauto_manager.py download` (and `run` = download + upload) |
| 3. Lambda: every uploaded image → Rekognition → DynamoDB `rekognitionAnalysesDB` | `serverless/project_4_myauto_rekognition/` (`handler.py` + `serverless.yml`) |
| 4. structural diagram | `serverless/project_4_myauto_rekognition/diagram.drawio` + Mermaid above |

`myauto_manager.py` is a separate script like `vpc_manager.py`, written with `argparse` because the
assignment asks for it. It reuses `init_client()` and `bucket_exists()` from `src/s3_manager`, so the
same `.env` credentials work. The download uses `requests` with a thread pool (no new dependency,
the lecturer's script used `aiohttp`).
Lecturer function names kept: `auto_page_n()`, `download_image()`, `upload_to_s3()` (script) and
`start_processing_media()`, `get_image_labels()`, `make_item()` (Lambda).

```bash
# deploy first, it prints the bucket name (MyAutoBucketName)
cd serverless && npm run deploy:myauto && cd ..

# download: 2 pages, at most 10 cars, 3 photos each, Toyota (Mans id 41), 2015-2020, up to $15,000
poetry run python myauto_manager.py download --pages 2 --limit 10 --max-photos 3 \
    --manufacturer-id 41 --year-from 2015 --year-to 2020 --price-to 15000 --zip

# upload the whole folder (recursively); --dry-run only lists the keys, --skip-existing
# doesn't upload (and doesn't analyse again) what is already in the bucket
poetry run python myauto_manager.py upload --bucket myauto-images-<account-id>-dev --dry-run
poetry run python myauto_manager.py upload --bucket myauto-images-<account-id>-dev

# or both in one go
poetry run python myauto_manager.py run --bucket myauto-images-<account-id>-dev --limit 5

# what Rekognition found
poetry run python myauto_manager.py results --limit 5 [--car-id 123456]
```

| Argument | Action | Default | Meaning |
|---|---|---|---|
| `--pages N` | download, run | `1` | listing pages to read (about 15 cars each) |
| `--limit N` | download, run | all | stop after N cars |
| `--max-photos N` | download, run | all | at most N photos per car |
| `--output-dir DIR` | download, run | `downloaded_images` | where to save; photos go to `DIR/{car_id}/{car_id}_{n}.jpg` |
| `--size large\|thumbs` | download, run | `large` | photo size folder on `static.my.ge` |
| `--zip` | download, run | off | also write `DIR.zip` (keeps the car folders) |
| `--manufacturer-id ID` | download, run | all | myauto.ge manufacturer id (API parameter `Mans`) |
| `--year-from` / `--year-to` | download, run | all | production year range (`ProdYearFrom` / `ProdYearTo`) |
| `--price-from` / `--price-to` | download, run | all | price range in USD (`PriceFrom` / `PriceTo`, `CurrencyID=3`) |
| `--bucket NAME` | upload, run | `MYAUTO_BUCKET` | the bucket from `npm run deploy:myauto` |
| `--source-dir DIR` | upload | `downloaded_images` | folder to upload, with all subfolders |
| `--prefix P` | upload, run | `myauto/` | key prefix: `myauto/{car_id}/{car_id}_{n}.jpg` |
| `--skip-existing` | upload, run | off | `head_object` first, skip keys already in the bucket |
| `--dry-run` | upload, run | off | print the keys, upload nothing |
| `--workers N` | download, upload, run | `8` | parallel downloads / uploads |
| `--table T` / `--limit N` / `--car-id ID` | results | `rekognitionAnalysesDB` / `10` / all | what to show |
| `-v` / `--region` | before the action | off / `AWS_REGION` | debug logs / AWS region |

The filters are sent to the API **and** checked again on our side (`filter_items()` compares
`man_id`, `prod_year`, `price_usd` of every car), so they hold even if myauto.ge ignores a parameter.

**The Lambda function** (`handler.start_processing_media`) runs for every new `.jpg`, `.jpeg` or
`.png` (three S3 triggers, an S3 rule has only one suffix). It decodes the key, calls
`DetectLabels` (at most 15 labels, at least 70 % confidence) and `DetectText`, and saves one item
per image. The table key is `imageKey` (`bucket/key`), so uploading the same photo again replaces
its item instead of adding a duplicate. An item looks like:

```json
{
  "imageKey": "myauto-images-123456789012-dev/myauto/123456/123456_1.jpg",
  "bucket": "myauto-images-123456789012-dev",
  "key": "myauto/123456/123456_1.jpg",
  "carId": "123456",
  "sizeBytes": 184320,
  "labels": [{"Name": "Car", "Confidence": 99.5, "Parents": ["Vehicle", "Transportation"], "Categories": ["Vehicles and Automotive"]}],
  "labelNames": ["Car", "Wheel", "Tire", "Sedan"],
  "detectedText": [{"Text": "AA-123-BB", "Confidence": 98.2}],
  "labelModelVersion": "3.0",
  "textModelVersion": "3.0",
  "analyzedAt": "2026-12-01T12:00:00+00:00"
}
```

Uploading many photos at once starts many Lambda runs at the same time, so:

- the table is **on-demand** (`PAY_PER_REQUEST`): 1 provisioned write unit (the Lecture 6 table)
  would throttle;
- the Rekognition and DynamoDB clients use botocore's **adaptive retries** (up to 10 attempts),
  so `ThrottlingException` waits and retries instead of failing;
- a photo Rekognition can't read (`InvalidImageFormatException`, `ImageTooLargeException`) is
  saved with `error` instead of failing again on every retry; other errors fail the run after the
  remaining records are done, so Lambda retries the event.

Nothing is written back to the bucket, so an upload runs the function exactly once (no recursive
Lambda). Logs: Lambda console → `myauto-rekognition-dev-startProcessingMedia` → *Monitor* →
*View CloudWatch logs*. Results: DynamoDB console → `rekognitionAnalysesDB` → *Explore table items*,
or `myauto_manager.py results`. The table name is fixed (the assignment asks for exactly
`rekognitionAnalysesDB`), so only one stage of this stack can be deployed at a time.

Changes compared with the lecturer's scripts:

| Lecturer | Here |
|---|---|
| `myauto_scrapper.py`: photo downloads sent without the browser headers | same headers for the API and the photos |
| zip written with `arcname=file`: every photo in the root, names can clash | zip keeps `{car_id}/` folders |
| all photos in one folder | one folder per car, so the upload is really recursive and the S3 keys carry the car id |
| a half-written file looks like a finished download | written to `.part` first, renamed when complete; existing files skipped |
| a Cloudflare page crashes `response.json()` | `MyAutoBlockedError` with a clear message, exit code 1 |
| only download errors caught; an upload error per file printed | failures counted and listed, the rest keeps going, exit code 1 if any failed |
| `handler.py`: only `.jpeg`, `.png` (myauto.ge photos are `.jpg`), extension from the encoded key | `.jpg` / `.jpeg` / `.png`, key decoded, extension lower-cased |
| `DetectLabels` only, floats saved as strings | `DetectLabels` + `DetectText`, `Decimal` numbers |
| random `uuid1` id → a re-upload creates a duplicate item | `imageKey` as table key |
| provisioned 1/1 table | on-demand table |

**myauto.ge and Cloudflare:** the site is behind Cloudflare's bot check. When it answers with its
"Just a moment..." page (HTTP 403) instead of JSON, `download` stops with:
`myauto.ge answered with HTTP 403 instead of JSON. That is usually Cloudflare's bot check ...`.
Try again later or from another network. `upload` works with any folder of images, so the AWS
part can still be tested (`upload --source-dir some/folder`).

To remove it, empty the bucket first (CloudFormation can't delete a bucket with files in it):

```bash
aws s3 rm s3://myauto-images-<account-id>-dev --recursive
cd serverless && npm run remove:myauto
```

### Inspirational quotes

`quotes.py` calls `https://api.quotable.kurokeita.dev/api/quotes/random` with `requests` (with the
same browser user-agent as the lecture script and a 10 second timeout). With an author it adds
`?author=...`, which accepts the full name (`Nelson Mandela`) or the slug (`nelson-mandela`). The
answer looks like this:

```json
{"quote": {"id": "WAn2olKpNv", "content": "...", "tags": [...],
           "author": {"name": "Nelson Mandela", "slug": "nelson-mandela", "bio": "...", ...}}}
```

The command prints it like the lecture script (text, `---`, author). For an author the API doesn't
know, it still answers `200 OK`, but with `{}`, so `get_quote()` raises "No quotes found for author".
The assignment's example author **Linus Torvalds is not in the API's database** (checked on
2026-10-28: `{}` for the name, `422 Author with slug linus-torvalds not found` for the slug), so
`quote --inspire "Linus Torvalds"` prints that error; any author from the API works.

`--inspire` is an option with an optional value: alone it means "any author", with a value it is
the author. Typer options always need a value (Click's `is_flag=False, flag_value=""` trick is
ignored by Typer 0.27), so `OptionalInspireCommand.parse_args` in `cli.py` gives a bare
`--inspire` (last word, or followed by another option like `--save`) an empty value before Typer
parses the arguments, like the `host BUCKET` shortcut does. That's why BUCKET must come before it, otherwise
`--inspire my-bucket` would read the bucket name as the author. `--save` checks the bucket first,
then saves the whole `quote` object (text, author, tags) with `put_object` as pretty-printed JSON
with `Content-Type: application/json`. Without `--save` no AWS call is made, so plain `--inspire`
works without credentials.

### VPC infrastructure with argparse

`vpc_manager.py` is a separate script, written with `argparse` instead of Typer because the
assignment asks for it. It reuses `client.init_client(region, service="ec2", config=...)`, so the
same `.env` credentials work (including `AWS_SESSION_TOKEN` for AWS Academy). The IAM user needs
EC2/VPC permissions (e.g. `AmazonVPCFullAccess`).

```bash
# 3 public + 3 private subnets, spread over all available Availability Zones
python vpc_manager.py create --vpc-name my-vpc --public-subnets 3 --private-subnets 3

# only show what would be created (no create call is sent to AWS)
python vpc_manager.py create --vpc-name my-vpc --public-subnets 3 --private-subnets 4 --dry-run

# every option: smaller /26 subnets in the first 2 zones, plus a NAT gateway for the private ones
python vpc_manager.py create --vpc-name my-vpc --vpc-cidr 10.0.0.0/16 \
    --public-subnets 2 --private-subnets 4 --subnet-prefix 26 --az-count 2 --nat [--region us-east-1]

# show the VPCs this script created and their subnets
python vpc_manager.py list [--vpc-name my-vpc]

# delete everything again (NAT gateway and Elastic IP included)
python vpc_manager.py destroy --vpc-name my-vpc

# -v before the action shows debug logs
python vpc_manager.py -v create --vpc-name my-vpc
```

| `create` argument | Default | Meaning |
|---|---|---|
| `--vpc-name NAME` | required | Name tag of the VPC; other resources are named after it |
| `--vpc-cidr CIDR` | `10.0.0.0/16` | IPv4 block of the VPC, `/16`–`/28` |
| `--public-subnets N` | `1` | number of public subnets (0 or more) |
| `--private-subnets M` | `1` | number of private subnets (0 or more) |
| `--subnet-prefix PREFIX` | `24` | size of each subnet (`24` or `/24` = 256 addresses, 251 usable) |
| `--az AZ` | – | put every subnet in this one zone |
| `--az-count K` | all zones | spread the subnets over the first K available zones (not together with `--az`) |
| `--nat` | off | NAT gateway + Elastic IP so private subnets can reach the internet (billed per hour) |
| `--dry-run` | off | print the plan (names, CIDRs, zones, route tables) and stop |
| `--region REGION` | `AWS_REGION` or `us-east-1` | region of the VPC |

**What `create` builds** (every resource is tagged `Name=...` and `ManagedBy=vpc_manager`, subnets
also `Tier=public|private`), e.g. for `--public-subnets 2 --private-subnets 3 --nat` in a region
with zones a and b:

```text
VPC my-vpc (10.0.0.0/16, DNS hostnames on)
├── Internet Gateway my-vpc-igw (attached)
├── my-vpc-public-1   10.0.0.0/24  us-east-1a  public IP on launch ─┐
├── my-vpc-public-2   10.0.1.0/24  us-east-1b  public IP on launch ─┴─ my-vpc-public-rt:  local + 0.0.0.0/0 → IGW
├── my-vpc-private-1  10.0.2.0/24  us-east-1a ─┐
├── my-vpc-private-2  10.0.3.0/24  us-east-1b ─┼─ my-vpc-private-rt: local (+ 0.0.0.0/0 → NAT with --nat)
├── my-vpc-private-3  10.0.4.0/24  us-east-1a ─┘
└── NAT gateway my-vpc-nat + Elastic IP my-vpc-nat-eip (only with --nat, inside my-vpc-public-1)
```

- **CIDR blocks** are calculated by `plan_subnets()`: `ipaddress.ip_network(vpc).subnets(new_prefix=24)`
  cuts the VPC into equal blocks, public subnets take the first ones, private subnets the next ones.
  So they never overlap and are always inside the VPC.
- **Availability Zones**: `assign_zones()` goes round-robin, separately for public and private, so
  `public-1` and `private-1` are in the same zone (a typical "one public + one private subnet per
  zone" layout). Using several zones means the network keeps working if one zone goes down.
- **Shared route tables**: all public subnets use `my-vpc-public-rt`, all private ones
  `my-vpc-private-rt`. One route table per subnet would also hit the AWS default limit of
  200 route tables per VPC. A kind with 0 subnets gets no route table.
- **Many requests**: 200 subnets mean about 500 API calls in a row, so the EC2 client uses
  botocore's `standard` retry mode with 10 attempts; throttling errors (`RequestLimitExceeded`) are
  retried with backoff instead of stopping the script halfway.

A VPC with the same name that was created by the script is refused, because `destroy` finds the
VPC by its name. If AWS fails halfway, the error message suggests running `destroy`, which also
cleans up a half-created setup.

**Validation before any AWS call.** `main()` checks everything first, so a bad request creates
nothing (argparse error, exit code 2):

- the counts are whole numbers ≥ 0, and **public + private is between 1 and 200** — 200 subnets per
  VPC is the AWS default quota; more is possible only after asking AWS Support for an increase
- the VPC CIDR is a valid IPv4 network (`strict=True` rejects host bits, e.g. `10.0.0.1/16`) with a
  prefix between `/16` and `/28`; a public (non-RFC 1918) range only gives a warning
- the subnet prefix is between the VPC's prefix and `/28`, and the VPC has room for that many
  subnets of that size, e.g. `VPC 10.0.0.0/20 fits only 16 /24 subnets, 20 requested. Use
  --subnet-prefix 25 or a bigger --vpc-cidr.`
- `--nat` needs at least one public subnet (the NAT gateway lives there) and one private subnet
- `--az` and `--az-count` can't be used together, `--az-count` is ≥ 1 (and not more than the zones
  the region has — this one is checked with `describe_availability_zones`)

#### Public vs private subnets

AWS has no "public" switch on a subnet. What makes a subnet public or private is its **route
table**:

| | Public subnet | Private subnet |
|---|---|---|
| Route `0.0.0.0/0` | → Internet Gateway | none (or → NAT gateway) |
| Public IP for new instances | yes (`MapPublicIpOnLaunch`) | no, private IP only |
| Reachable from the internet | yes, if the security group allows it | no |
| Can reach the internet | yes, directly | only through a NAT gateway (outgoing only), otherwise no |
| Typical use | load balancers, bastion hosts, NAT gateways, public web servers | databases, application servers, internal services |

Both kinds always have the `local` route, so instances in public and private subnets of the same
VPC can talk to each other. The usual design puts only the entry points in public subnets and
everything else in private ones, which keeps the attack surface small. A **NAT gateway** sits in a
public subnet with an Elastic IP; private instances send outgoing traffic (OS updates, API calls)
to it and it forwards it through the Internet Gateway, but nobody outside can open a connection to
them. It is billed per hour plus per GB, which is why `--nat` is off by default — run `destroy`
soon after testing.

#### Compared with the lecture script

The lecture's `lecture_8/main.py` has the same building blocks, with hard-coded values and no
argparse. Where they live here:

| Lecture function | `vpc_manager.py` |
|---|---|
| `list_vpcs()` | `list_vpcs(ec2, name=None)` + `list` action (only this script's VPCs, with subnets) |
| `create_vpc()` (fixed `10.0.0.0/16`), `add_name_tag()` | `create_vpc(ec2, name, cidr)` — `--vpc-cidr`, Name tag sent with `TagSpecifications` |
| `create_or_get_igw()`, `attach_igw_to_vpc()` | `create_internet_gateway()` (create + attach) |
| `create_subnet(vpc_id, cidr_block, subnet_name)` | `create_subnet(ec2, vpc_id, subnet)` — CIDR and zone come from `plan_subnets()` / `assign_zones()` |
| `create_route_table_with_route()` | `create_route_table(..., "public", igw_id=...)` |
| `create_route_table_without_route()` | `create_route_table(..., "private")` (or `nat_id=...` with `--nat`) |
| `associate_route_table_to_subnet()` | `associate_route_table_to_subnet()` |
| `enable_auto_public_ips(subnet_id, action)` | `enable_auto_public_ips()` (public subnets only) |

In the lecture script the subnet CIDRs (`10.22.9.0/24`, `10.22.14.0/24`) are typed by hand, AWS
picks the zone, and the VPC ID is hard-coded. Here the blocks are calculated for any N, checked
before AWS is called, and everything can be deleted again with `destroy`.

**Why `destroy` deletes in this order.** AWS refuses to delete something that another resource
still depends on and answers with `DependencyViolation`. So for every VPC with the Name tag and
`ManagedBy=vpc_manager`:

1. delete the NAT gateways (`delete_nat_gateway`) and wait until they are gone
   (`nat_gateway_deleted` waiter, about a minute)
2. release their Elastic IPs (`release_address`), plus any Elastic IP tagged `my-vpc-nat-eip` that a
   failed `create` left behind — the Internet Gateway can't be detached while the VPC still has
   a mapped public address, and an unused Elastic IP keeps costing money
3. detach the Internet Gateway from the VPC (`detach_internet_gateway`)
4. delete the Internet Gateway (`delete_internet_gateway`)
5. delete the subnets, which also removes their route table associations, then the custom route
   tables (the main route table is skipped, AWS deletes it with the VPC)
6. delete the VPC; its default security group and network ACL go with it

The `ManagedBy` tag means `destroy` never touches a VPC the script did not create, even with the
same name. Missing pieces (no NAT, no IGW, no subnets) are skipped, so it also works after a failed
`create`. If something else still lives in the VPC (an EC2 instance, a load balancer), the script
stops with a clear `DependencyViolation` message.

### EC2 instance with argparse

`ec2_manager.py` launches one EC2 instance into a VPC and subnet that already exist (for example
the ones `vpc_manager.py create` made) and checks that SSH really answers. Like `vpc_manager.py` it
uses `argparse` and `client.init_client(region, service="ec2", config=...)`, so the same `.env`
credentials work, and it imports `RETRY_CONFIG`, `positive_int` and `vpc_filter` from
`vpc_manager.py` instead of copying them. No new dependency is needed (`requests` is already used).

```bash
# find a VPC and a PUBLIC subnet (route 0.0.0.0/0 -> Internet Gateway)
python vpc_manager.py list

# check everything and show the plan, create nothing
python ec2_manager.py launch --name web1 --vpc-id vpc-0123456789abcdef0 \
    --subnet-id subnet-0123456789abcdef0 --dry-run

# launch it (SSH allowed from your external IP)
python ec2_manager.py launch --name web1 --vpc-id vpc-0123456789abcdef0 \
    --subnet-id subnet-0123456789abcdef0

# allow SSH from another IP or network instead
python ec2_manager.py launch --name web1 --vpc-id ... --subnet-id ... --custom-ssh-ip 198.51.100.0/24

# connect, then remove the instance, security group, key pair and .pem
ssh -i web1-key.pem ec2-user@<public ip>
python ec2_manager.py terminate --name web1
```

| Option | Default | Meaning |
|---|---|---|
| `--name NAME` | required | Name tag of the instance; also `NAME-key` (key pair + `NAME-key.pem`) and `NAME-ssh-sg` |
| `--vpc-id ID` | required | VPC to launch into, `vpc-` + 8 or 17 hex characters |
| `--subnet-id ID` | required | subnet of that VPC; must be public for the port 22 check |
| `--custom-ssh-ip IP[/PREFIX]` | your external IP `/32` | who may connect to port 22; a bare IP becomes `/32` |
| `--arch` | `x86_64` | `x86_64` or `arm64` (AMI architecture) |
| `--instance-type` | `t3.micro` / `t4g.micro` | must match `--arch` |
| `--key-dir DIR` | current folder | where the `.pem` file is written |
| `--ssh-timeout SECONDS` | `180` | how long to wait for port 22 |
| `--dry-run` | off | validate and show the plan only |
| `--region` | `AWS_REGION` or `us-east-1` | region of the VPC |
| `-v` / `--verbose` | off | debug logs and the full traceback of an error |

Example output:

```text
INFO VPC vpc-0123456789abcdef0 found (10.0.0.0/16)
INFO Subnet subnet-0123456789abcdef0 found (10.0.0.0/24, us-east-1a)
INFO Latest Amazon Linux 2023 AMI: ami-0... (al2023-ami-2023.6.20241121.0-kernel-6.1-x86_64)
INFO Your external IP address is 203.0.113.7 (from https://checkip.amazonaws.com)
...
Instance 'web1' launched:
  instance_id      i-0...
  ami              ami-0... (al2023-ami-2023.6.20241121.0-kernel-6.1-x86_64, created 2024-11-21)
  instance_type    t3.micro
  subnet           subnet-0... (10.0.0.0/24, us-east-1a, public, 0.0.0.0/0 -> igw-0...)
  public_ip        3.85.10.20
  security_group   sg-0... (22/tcp from 203.0.113.7/32)
  key_file         web1-key.pem (0400)
Checking port 22 on 3.85.10.20 (up to 180s) ...
Port 22 reachable: SSH-2.0-OpenSSH_8.7
Connect with: ssh -i web1-key.pem ec2-user@3.85.10.20
```

**What `launch` does, step by step:**

1. **Validate the IDs.** First only the format, as an argparse `type` (`aws_id("vpc")`), so a typo
   like `vpc-xyz` stops with exit code 2 before any request. Then with AWS: `describe_vpcs(VpcIds=[...])`
   and `describe_subnets(SubnetIds=[...])` (both must be `available`), the subnet's `VpcId` must be
   the given VPC, and the subnet needs a free IP address. A wrong ID comes back from AWS as
   `InvalidVpcID.NotFound` / `InvalidSubnetID.NotFound`.
2. **Public subnet?** `internet_gateway_route()` reads the subnet's route table (its own
   association, otherwise the VPC's main table) and looks for an active `0.0.0.0/0 → igw-...` route.
   Without it only a warning is shown — the instance can still be launched, but nobody on the
   internet can reach port 22.
3. **Latest Amazon Linux 2023 AMI.** "Amazon Linux 3" is the third generation, officially called
   Amazon Linux 2023. AMI IDs are different in every region and change with every release, so they
   are never hard-coded: `describe_images(Owners=["amazon"], Filters=[name
   "al2023-ami-2023.*-kernel-*-x86_64", architecture, available, ebs, hvm])` and the image with the
   newest `CreationDate` wins. `Owners=["amazon"]` matters: anyone can publish an AMI with a
   similar name, but only AWS publishes as `amazon`. The `minimal` variant is skipped.
4. **SSH source IP.** `get_external_ip()` asks `https://checkip.amazonaws.com` (fallback
   `https://api.ipify.org`), which answer with the public IP the internet sees — not the local
   `192.168.x.x` address of the laptop, which AWS never sees because of the home router's NAT. The
   answer is checked with `ipaddress.IPv4Address`. `--custom-ssh-ip` skips the lookup.
5. **Key pair + `.pem`.** `create_key_pair(KeyType="rsa", KeyFormat="pem")` returns the private key
   only once. `save_private_key()` writes it with `os.open(path, O_WRONLY | O_CREAT | O_EXCL, 0o600)`
   — `O_EXCL` never overwrites an existing file and the key is never readable by others, not even
   for a moment — and then `os.chmod(path, 0o400)`: read-only for the owner. `ssh` refuses a key
   that others can read (`UNPROTECTED PRIVATE KEY FILE!`). `*.pem` is in `.gitignore`.
6. **Security group** in the VPC with one ingress rule: TCP 22 from `<ip>/32` only.
7. **`run_instances`** with a network interface in the subnet (`AssociatePublicIpAddress: True`,
   so it also works in a subnet without auto-assigned public IPs), the key pair, the security
   group, IMDSv2 required, and `Name` + `ManagedBy=ec2_manager` tags on the instance and its volume.
8. **Wait until active.** The `instance_running` waiter polls `describe_instances` every 5 s, then
   the public IP is read.
9. **Port 22 check with `socket`.** `running` only means the VM has started; sshd needs a few more
   seconds. `wait_for_port()` calls `socket.create_connection((ip, 22), timeout=5)` every 5 s until
   `--ssh-timeout`. sshd greets each connection with a line like `SSH-2.0-OpenSSH_8.7`, which is
   read with `recv()` and printed — proof that it is really SSH answering, not just an open port.

**Rollback.** If a step after the first create fails (no capacity, wrong instance type, permission
denied on `RunInstances`, Ctrl+C while waiting), `rollback()` removes what was already created,
newest first: instance (and waits until it is terminated), security group, key pair, `.pem`. Only
the port 22 check is not rolled back: the instance is running and may just need more time, so the
script prints the `ssh` command and the `terminate` command and exits with code 1.

**`terminate`** finds everything by name and the `ManagedBy=ec2_manager` tag, so it never deletes
something it did not create: terminate the instance and wait (`instance_terminated`) — a security
group can't be deleted while an instance uses it — then delete the security group (retrying
`DependencyViolation` while the network interface is still detaching), the key pair and the local
`.pem` (only when the key pair was found, never an unrelated file).

**Errors.** Every boto3 call can raise `botocore.exceptions.ClientError`; `main()` catches it with
`try`/`except` and `format_aws_error()` prints one line with the AWS error code, a short label and a
hint instead of a traceback (the full traceback only with `-v`):

```text
Error [InvalidSubnetID.NotFound] Invalid ID: The subnet ID 'subnet-0123456789abcdef0' does not exist (DescribeSubnets)
  Hint: Check the ID and --region (python vpc_manager.py list shows your VPCs).

Error [UnauthorizedOperation] Permission denied: You are not authorized to perform this operation (RunInstances)
  Hint: Your IAM user/role is not allowed to do this. In AWS Academy only some actions, regions and instance types are allowed.
```

| AWS error code | Label | Typical cause |
|---|---|---|
| `UnauthorizedOperation`, `AccessDenied*` | Permission denied | IAM policy / AWS Academy lab limits (the long "Encoded authorization failure message" is cut off) |
| `InvalidVpcID.NotFound` / `.Malformed`, `InvalidSubnetID.*` | Invalid ID | typo, or the ID is in another region |
| `AuthFailure`, `InvalidClientTokenId` | Invalid credentials | wrong keys in `.env` |
| `ExpiredToken`, `RequestExpired` | Session expired | AWS Academy session over, copy new credentials |
| `InvalidKeyPair.Duplicate`, `InvalidGroup.Duplicate` | Already exists | the name was used before, run `terminate` |
| `InsufficientInstanceCapacity`, `Unsupported` | No capacity / Not supported | instance type not available in that zone |
| `VcpuLimitExceeded`, `InstanceLimitExceeded` | Quota reached | too many running instances |
| `InvalidParameterValue`, `InvalidParameterCombination` | Invalid parameter | e.g. `t3.micro` with `--arch arm64` |

Other problems get a plain `Error: ...` line: a waiter that gave up, no credentials,
no network, a subnet in another VPC, an existing `.pem`, no external IP found.

### Logging and errors

Every module creates its own logger with `logging.getLogger(__name__)`. Logging is configured only
once, in the CLI: our own logs are shown at `INFO` level (`DEBUG` with `--verbose`), while logs from
boto3 and other libraries are kept at `WARNING` because they are very noisy.

All commands run inside `main()`, which catches the expected error types and prints one readable line
with exit code `1`:

- `ClientError`: AWS returned an error. The error code (e.g. `BucketNotEmpty`) is mapped to a
  friendlier message.
- `NoCredentialsError`, `ParamValidationError` and other `BotoCoreError`s: problems before a
  response arrives (missing credentials, invalid input, network).
- `requests` errors: a download or an API call (quotes) failed.
- `ValueError`: invalid input such as an unknown ACL.

Unexpected errors are not caught, so real bugs still show a full traceback.

## Testing

```bash
poetry run pytest -v
```

The tests run offline and don't need an AWS account. Instead of a real boto3 client, they pass a
`unittest.mock.MagicMock`, which records every method call. The tests then check that the right
request was sent, for example that `create_bucket` has no `LocationConstraint` in `us-east-1`.
For the URL download, `requests.get` is patched so that no real HTTP request happens, and it returns
the first bytes of real PNG / JPEG / MP4 / HTML files so python-magic runs for real. CLI commands are
tested with Typer's `CliRunner` and the same fake client.

What is covered:

- the generated policy JSON (whole bucket and prefix-only) and that it is sent to AWS as a JSON string
- `read_bucket_policy` returning `None` when the bucket has no policy
- `ensure_bucket_policy` skipping a bucket with a policy, and otherwise turning off Block Public
  Access and applying the prefix policy
- region handling and `--enable-acl` in `create_bucket`
- `bucket_exists` returning `False` for 404 and raising for 403
- `ensure_bucket` creating a missing bucket and skipping an existing one
- `bucket delete`: reporting a missing bucket, deleting an existing one, and keeping it when the
  confirmation is declined
- the object key and Content-Type for both upload functions
- small uploads sent with one `put_object`, and `auto` switching to multipart at the threshold
- multipart uploads: the file split into the right parts, parts completed in order with their
  ETags, the upload aborted when a part fails, and parts under 5 MiB rejected
- file type validation for URL downloads and `--validate-mime` uploads: allowed types accepted,
  missing extension added, unsupported type and wrong extension rejected before uploading
- the lifecycle rule (120 days by default, prefix without leading slash), and `lifecycle get`
  returning "no policy" for `NoSuchLifecycleConfiguration`
- rejecting an unknown ACL before calling AWS
- `get_object_info` returning size and type, `None` for 404 and raising for 403, and
  `delete_object` sending the right bucket and key
- `object file`: `-del` and `--delete` deleting an existing object, reporting a missing object or
  bucket without deleting anything, and only showing info when the flag is not given
- versioning: reading `Enabled` / `Suspended` / never enabled, enabling and suspending, listing
  versions (other keys and delete markers skipped, newest first, across pages), copying the
  second-to-last version with its `VersionId`, and rejecting `-rp` with fewer than 2 versions
- `bucket versioning` and `object file -ver` / `-rp` output, and rejecting two `object file` flags at once
- organizing by extension: the folder name for each key (lowercase, last extension, `None` for keys
  in a folder or without an extension), listing only the root with `Delimiter="/"`, a `copy_object`
  plus `delete_object` for every moved file, the count per extension, and skipping files without
  an extension
- `bucket organize`: the `csv - 2` / `jpg - 1` output, requiring `-ext`, reporting a missing bucket,
  and "Nothing to organize" when no file can be moved
- Catch UP 2 features: `bucket create --region ... -vers` (client created for that region, then
  versioning enabled), `put_bucket_encryption` with AES256 and reading the algorithm (or `None`),
  `bucket encryption` requiring a flag, `--method upload_file|upload_fileobj` calling boto3's
  managed uploads with the Content-Type, `get_objects` across pages with the prefix, `object list`
  output and empty bucket, `-rbt` copying the chosen version and rejecting unknown or latest ids,
  `--unknown` moving files without an extension, and the multiple policy (bucket and object ARNs,
  confirmation before applying)
- static website hosting: the website configuration with and without an error document, turning it
  off, reading it (or `None`), the website URL with a dash or a dot by region, the Content-Type
  per extension (CSS / JS not `text/plain`, charset for text) and from the content for unknown
  extensions, `no-cache` for HTML, folder uploads keeping subfolders and skipping `.DS_Store`, the
  `--prefix`, a missing bucket, the order of the `host deploy` steps, creating a missing bucket,
  no AWS call at all when `index.html` is missing (with the `npm run build` hint for a React
  project), the bucket region (`None` → us-east-1, `EU` → eu-west-1), and the `host` command output
- my own host arguments: the error page found in the folder or next to the file, missing error page
  and `--spa` with `--error-document` rejected before any AWS call, the error page uploaded with its
  key (also in a subfolder), `--open` calling `typer.launch` with the URL (patched), the warning
  when the error page is not in the bucket, and `host delete` with and without `--purge` (every page
  of objects deleted, nothing deleted when the confirmation is declined)
- the one-command host task: `host BUCKET --source FOLDER` running every deploy step (public access,
  policy, `WebsiteConfiguration`, upload, URL), `host deploy -s`, PATH and `--source` both or neither
  rejected before any AWS call, `host status` still not taken as a bucket name, and `python main.py`
  running the CLI (subprocess)
- the Lambda function (loaded from its file, S3 client and HTTP pool replaced by mocks): the
  URL-encoded key decoded, the result saved as `.json` with `application/json`, non-images
  skipped, the API Ninjas request (header, form field), a missing key or an API error saved as
  `{"error"}` without crashing, and the Hugging Face provider
- `detection.py`: the zip contains only the handler, the `LabRole` ARN, create vs update of the
  function (with the right waiter), the permission limited to the bucket and account (and an
  existing one ignored), other bucket notifications kept and old triggers replaced, the permission
  added before the trigger, polling and timeout for the result (fake clock), an old result deleted
  before uploading, `.gif` rejected, both API answer formats, and the `detect` command output
  (missing key in `.env`, region of the bucket, role from `.env`)
- the organize Lambda function (loaded from its file, S3 client mocked): `demo.csv` copied to
  `csv/demo.csv` and the original deleted, URL-encoded keys decoded, upper-case extensions in a
  lower-case folder, keys in a folder skipped (the copy's own event, so no loop), files without an
  extension skipped or moved to `unknown/`, and several records in one event
- `organizer.py`: other bucket notifications kept and an old trigger replaced, a bucket with the
  detection trigger refused before any function is created, the handler and `MOVE_UNKNOWN` sent to
  `create_function`, the zip contains only the handler, the permission added before the trigger,
  and removing the trigger and function; `organize deploy` / `organize delete` output, a missing
  bucket, and `detect image --output` writing the model's answer to a file
- image analysis function (`aws_lambda/image_analysis.py`, loaded from its file with a fake S3
  client and HTTP pool): one `json/{api_type}_{name}.json` per API type with Content-Type, keys
  decoded and folders kept, non-images and `json/` keys skipped, the image sent as multipart field
  `image` with its file name, celebrity searched by the file name, a missing key saved as an error
  without requests, one failing API (404 or exception) not stopping the others, `API_TYPES` and
  `RESULT_BUCKET`
- `analysis.py`: `--apis` parsing, the zip, deploy with handler, 60 s timeout, environment,
  `image-analysis-*` trigger ids and the permission before the trigger, buckets with the detect or
  organize trigger refused, removing only its own triggers, reading the function settings, old
  results deleted before uploading, `requests` calls for `analyze local`, local files with the S3
  names, and the one-line summaries; `analyze deploy / image / local / delete` output
- quotes (`requests.get` patched): no `author` parameter for a random quote, the author sent as
  `params`, `{}` from the API turned into "No quotes found for author 'Linus Torvalds'", the
  lecture's output format, the default key `quotes/<slug>/<id>.json`, the JSON body and
  Content-Type sent with `put_object`, and `.json` added to a custom key
- `quote` command: `--inspire` with and without an author (no AWS call without `--save`),
  `--save` with the default and a custom key, and requiring `--inspire`, a bucket for `--save`
  and an existing bucket (checked before calling the API)
- Lecture 6 form functions (`serverless/project_1_form/handler.py`, loaded from its file with a fake
  DynamoDB client): a valid form saved with every field as `S` and the table from `DYNAMO_DB_TABLE`,
  values trimmed, the CORS header on every answer, missing / empty / non-text fields → 400 with their
  names and nothing saved, a body that is not a JSON object → 400, a base64 body decoded, a DynamoDB
  error → 500, `GET /` returning the page with the API URL written in and `form.js` inlined, and the
  page, `form.js` and the handler using the same field names
- Lecture 6 Rekognition functions (`serverless/project_2_rekognition/handler.py`, fake Rekognition
  and DynamoDB): the decoded key sent to `DetectLabels` and saved as an `Image` item with `Decimal`
  confidences, `.JPG` processed, `.mp4` starting a job with the SNS topic and role, other files
  skipped, a finished video job read page by page (`NextToken`) and saved as a summary, a failed job
  not saved, `make_item()` on nested data, and the summary's order
- Lecture 8 upload functions (`tests/test_serverless_hf_upload.py`, `serverless/project_3_hf_upload/handler.py`
  loaded from its file with fake S3, DynamoDB and `urllib3` clients): a valid upload sent to S3 (key
  `uploads/<id>/<name>`, real content type), to the Hugging Face URL of the chosen model with the
  Bearer token, and saved to DynamoDB with `Decimal` scores and `resultRaw`; JPEG / PNG / GIF / WEBP
  found from their bytes; a data URL prefix accepted; an unknown model, bad base64, an empty image,
  a non-image file and a file over 4 MB → 400 with nothing saved or sent; a body that is not a JSON
  object → 400; a base64 body decoded; unsafe file names cleaned (`../../etc/passwd` → `passwd`);
  a Hugging Face error, a text answer and a timeout saved with `status: "error"` → 502; a 402
  (credits used up) → a message pointing to API Ninjas with `providerStatus: 402` saved; the API
  Ninjas model sent to `v1/objectdetection` as multipart with `X-Api-Key` (and never the Hugging Face
  token), saved with `provider: "API Ninjas"`, working without a Hugging Face token, and its errors
  named "API Ninjas returned an error"; a missing token or key → 500 before anything happens; S3 and
  DynamoDB errors → 500; the CORS header; `GET /` with the CSS,
  JS, API URL and model list written in; and the page having every tag and id the code needs
- `vpc_manager.py` (`tests/test_vpc.py`, fake EC2 client): argparse types (counts ≥ 0, `--az-count`
  ≥ 1, `24` and `/24`); `plan_subnets()` (default 1 + 1, N + M sequential blocks inside the VPC that
  never overlap, only public / only private, exactly 200 allowed, 201 and 0 rejected, `--subnet-prefix`,
  "fits only 16 /24 subnets" with a suggested prefix, prefix out of range, bad VPC CIDRs: text, host
  bits, `/33`, IPv6, `/8`); round-robin zones per kind, `--az-count` more than the region has;
  `create` (CIDR + zone sent per subnet, public IPs only on public subnets, every resource tagged
  incl. `Tier`, two shared route tables with the right associations, no table for a kind with 0
  subnets, 200 subnets → 2 route tables, `--nat`: Elastic IP, NAT in the first public subnet,
  waiter, private route → NAT; `--nat` without private subnets and an existing name refused);
  `list_vpcs()` (sorted subnets, tier from the tag or `MapPublicIpOnLaunch`, filters); `destroy`
  (NAT deleted and Elastic IPs incl. a leaked one released before the IGW is detached, only
  pending/available NATs, safe order, main route table kept, leftover associations, partial setup,
  only `ManagedBy=vpc_manager` VPCs); CLI (11 bad `create` argument sets → exit 2 before any AWS
  call, the 200-limit message, retry config passed to `init_client`, `--dry-run` creates nothing and
  with `--az` sends no request at all, created IDs printed, `list` output, `DependencyViolation` and
  "not found" messages); `init_client(config=...)` passed to `boto3.client`
- `myauto_manager.py` (`tests/test_myauto_manager.py`, fake HTTP session and fake S3 / DynamoDB
  clients): the lecturer's API query kept and the filters added (`Mans`, `ProdYearFrom/To`,
  `PriceTo`); `filter_items()` checking manufacturer, year and price again and keeping cars with
  unknown values; photo URLs (`large` / `thumbs`, `--max-photos`); a 403 and an HTML page → the
  Cloudflare message; `--limit`, no duplicate cars, cars without photos skipped, stop at an empty
  page; one folder per car, a second run skipping everything, an HTML answer for a photo rejected
  with no file left, failures counted; the zip keeping `{car_id}/` folders; `collect_images()`
  (subfolders, `.JPEG`, `.txt` and hidden folders skipped); `s3_key()` prefixes; uploads with the
  right key and Content-Type, a missing bucket / folder refused, `--skip-existing`, `--dry-run`
  uploading nothing, one failed file not stopping the others; `results` deserializing DynamoDB items
  with `--limit` and `--car-id`; argparse defaults and bad values, `--bucket` / `MYAUTO_BUCKET`,
  a reversed year range, `run` downloading then uploading, AWS errors → exit code 1
- Lecture 8 optional Lambda (`tests/test_myauto_rekognition_handler.py`, `handler.py` loaded from
  its file with fake Rekognition and DynamoDB clients): the sample event, `car_id_from_key()`, both
  `DetectLabels` and `DetectText` called for the S3 object, the item shape (`imageKey`, `carId`,
  `Decimal` numbers, only `LINE` text, no `ResponseMetadata`), a URL-encoded key decoded, non-images
  skipped, an unreadable image saved with `error`, a failing image raised after the other images
  were saved, and `serverless.yml` using the table name `rekognitionAnalysesDB` and all three suffixes
- `ec2_manager.py` (`tests/test_ec2_manager.py`, fake EC2 client, patched `requests.get`, `socket`
  and `time`): argparse types (VPC / subnet ID format, a subnet ID passed as `--vpc-id`, IP → `/32`,
  CIDR with host bits and IPv6 rejected, bad names); the VPC and subnet checked with AWS (not
  available, subnet in another VPC, no free IP, `InvalidVpcID.NotFound` passed on); public vs private
  subnet from the route table (own association, main table fallback, NAT only, blackhole route);
  newest AL2023 image with `Owners=["amazon"]` and the arch filter, `minimal` skipped, none found;
  external IP with fallback service and a non-IP answer refused; `.pem` saved with mode `0400`, an
  existing file never overwritten, the AWS key pair deleted when the file can't be written; one
  ingress rule 22/tcp from the given CIDR, the group deleted if the rule fails; `run_instances`
  arguments and tags; port 22 retried until the SSH banner comes and a timeout; rollback after a
  failed `run_instances` / waiter; `terminate` order (instance → wait → security group → key pair →
  `.pem`), an unrelated `.pem` kept, `DependencyViolation` retried; readable errors (permission
  denied without the encoded blob, invalid ID, unknown code, waiter, no credentials); CLI (8 bad
  argument sets → exit 2 before any AWS call, launch output and `ssh` command, `--dry-run` creates
  nothing, port timeout keeps the instance, AWS errors → exit 1 without traceback, `terminate`)

I also tested all commands manually against a real AWS account.

## Possible future improvements

- `bucket delete --force` to delete all objects before deleting the bucket
- deleting several keys at once with `delete_objects`
- streaming large downloads directly to S3 instead of keeping them in memory
- uploading a custom policy from a JSON file
- a `--dry-run` option that shows what would happen without changing anything
- integration tests with [moto](https://github.com/getmoto/moto) or a local MinIO container
- a progress bar for multipart uploads, and uploading the parts in parallel
- resuming an interrupted multipart upload instead of starting again
- adding a lifecycle rule without replacing the existing ones
- `host deploy --delete-removed` to delete files that are not in the new build any more
- CloudFront in front of the website bucket for HTTPS and a custom domain
- drawing the detected boxes onto the image (Pillow) and saving it next to the JSON
- the API key in AWS Secrets Manager instead of a Lambda environment variable
- Lecture 6 form: an HTTP API (API Gateway v2) instead of the REST API (cheaper, simpler CORS), and
  a `GET /submissions` route to read the saved forms
- Lecture 6 Rekognition: text (`DetectText`) and face (`DetectFaces`) detection next to the labels,
  and a dead-letter queue for uploads the function could not process
- Lecture 8 upload: a presigned S3 URL so the browser uploads big images straight to S3 (no 4 MB
  limit), a `GET /results` page listing earlier uploads, and drawing the DETR boxes on the image

## Troubleshooting

**`myauto_manager.py download` says `myauto.ge answered with HTTP 403 ... Cloudflare's bot check`.**
myauto.ge blocked the request with its "Just a moment..." page. Wait a bit and try again, or use
another network (e.g. phone hotspot). The AWS part can be tested without it:
`python myauto_manager.py upload --source-dir <any folder with .jpg files> --bucket ...`.

**Photos are in the bucket but `myauto_manager.py results` shows nothing.**
Check that the keys end in `.jpg` / `.jpeg` / `.png` (S3 suffix rules are case-sensitive, so
`.JPG` doesn't trigger) and look at the logs: Lambda console → `myauto-rekognition-dev-startProcessingMedia`
→ *Monitor* → *View CloudWatch logs*. `ThrottlingException` after all retries means too many photos
at once: upload with fewer `--workers`, then `upload --skip-existing` won't re-upload the rest.

**`npm run remove:myauto` fails with `The bucket you tried to delete is not empty`.**
Empty it first: `aws s3 rm s3://myauto-images-<account-id>-dev --recursive`.

**The website shows `403 Forbidden`.**
The files are not public. Block Public Access may be on at the account level (S3 console →
*Block Public Access settings for this account*), which `host deploy` can't change for the bucket
alone, or the bucket policy was replaced afterwards. `poetry run s3-manager policy get BUCKET` shows
the current policy.

**The website shows `404 Not Found` with `NoSuchWebsiteConfiguration`.**
Website hosting is off. Run `host config BUCKET --enable` or `host deploy` again. Also check that
you use the website URL (`s3-website`) printed by the command, not the normal bucket URL.

**The React page is blank or the CLI says `No index.html ... Run 'npm run build' first`.**
Upload the build output, not the source: `npm run build` in `static_web_page/react-app/`, then
deploy `static_web_page/react-app/dist`. If the page is still blank, check the browser's DevTools
→ Network tab: `.js` files must have `Content-Type: text/javascript`.

**`detect image` says `No result ... after 60 seconds`.**
Open the function's logs: Lambda console → `object-detection` → *Monitor* → *View CloudWatch logs*.
A `.json` with `"error": "Invalid API Key."` means the key in `.env` is wrong (fix it and run
`detect deploy` again; `detect local` tests it without AWS). No log at all means the trigger did not
fire: check S3 console → the bucket → *Properties* → *Event notifications*.

**`detect deploy` fails with `InvalidParameterValueException` or `AccessDeniedException`.**
The role can't be used. In AWS Academy use the default (`LabRole`); otherwise pass `--role-arn` with
a role that Lambda can assume. A role created a few seconds ago may need a moment before Lambda
accepts it.

**`organize deploy` fails with `InvalidArgument: Configurations overlap`.**
The bucket already has another event notification for new objects (for example one added in the
console). A trigger without filter overlaps with every other `ObjectCreated` rule, so remove the
other one (S3 console → the bucket → *Properties* → *Event notifications*) or use another bucket.

**`analyze image` shows `error (404)` for classification (or another endpoint).**
The function worked, but that API Ninjas endpoint answered with an error, and the error is what was
saved. Check it without AWS: `analyze local sample.jpg`. `/v1/imageclassification` has no docs any
more and may be gone; deploy without it with `analyze deploy BUCKET --apis objectdetection,celebrity,ocr`.
`error (413)` or a size error for `ocr`: the free plan takes at most 200 KB, so use a smaller image.

**`analyze image` says `No result ... after 90 seconds`.**
Check the logs: Lambda console → `image-analysis` → *Monitor* → *View CloudWatch logs*. A
`Task timed out` there means the APIs were slower than 60 s; no log at all means the trigger did not
fire (S3 console → the bucket → *Properties* → *Event notifications*).

**A file uploaded to the organize bucket is not moved.**
Only files in the bucket root are moved (`notes/a.txt` stays), and files without an extension only
with `--unknown`. Otherwise check the logs: Lambda console → `organize-by-extension` → *Monitor* →
*View CloudWatch logs*.

**`serverless` asks to log in, or says the Serverless Framework V.4 needs a license.**
A global or `npx` serverless installed v4. Use the npm scripts in `serverless/` (`npm run
deploy:form`), which run the local v3 from `serverless/node_modules`, or call
`../node_modules/.bin/serverless` from a project folder.

**`npm run deploy:*` fails with `The security token included in the request is expired`.**
AWS Academy keys only last for the lab session. Start the lab again and copy the new keys from
*AWS Details* → *AWS CLI* into `~/.aws/credentials`.

**`npm run deploy:form` fails with `serverlessFORM-prod already exists`.**
A table with that name was created before by hand (the lecture's way). Delete it in the DynamoDB
console, or deploy a second copy with `npm run deploy:form -- --stage dev`.

**The form says `Error: Failed to fetch` or `set FORM_API_URL in js/config.js`.**
The page was not opened from the API's `GET /` URL, so it doesn't know where to post. Put the POST
endpoint into `serverless/project_1_form/static-web/js/config.js`, or open the `GET` URL from the
deploy output instead.

**`npm run remove:rekognition` fails with `The bucket you tried to delete is not empty`.**
CloudFormation doesn't delete files. Run `aws s3 rm s3://rekognition-media-<account-id>-dev
--recursive` first, then remove again.

**The upload page says `The server has no Hugging Face token configured` (or no API Ninjas key).**
`serverless/project_3_hf_upload/.env` is missing or has no value for that key. Create it from
`.env.example` and run `npm run deploy:hf` again (the key is copied into the Lambda at deploy time).

**The upload page says `Hugging Face credits are used up (402)`.**
The account's free monthly Inference Providers credit is spent (huggingface.co → Settings →
Billing shows the usage). Pick **Object detection (API Ninjas)** in the dropdown, wait for the
monthly reset, or add credits / PRO on Hugging Face.

**The upload page says `Hugging Face returned an error (503)` with `Model ... is currently loading`.**
Free Hugging Face models are unloaded when nobody uses them; the first call starts them (HTTP 503).
Wait the `estimated_time` seconds and submit again. `401` means a wrong or expired token: fix `.env`
and deploy again. `404` / `410` means Hugging Face doesn't serve that model on its free inference
API any more: replace it in `HF_MODELS`. `API Ninjas returned an error (400)` with `Invalid API Key`
means a wrong `API_NINJAS_KEY` in `.env`.

**`npm run remove:hf` fails with `The bucket you tried to delete is not empty`.**
Run `aws s3 rm s3://hf-image-uploads-<account-id>-prod --recursive` first, then remove again.

**Images get labels, but a video never shows up in DynamoDB.**
Check `startProcessingMedia`'s logs (`serverless logs -f startProcessingMedia`). An
`AccessDeniedException` for `StartLabelDetection` means Rekognition can't use LabRole to publish to
SNS (the role must trust `rekognition.amazonaws.com`); then video analysis is not possible in that
account. If the job started, check `handleLabelDetection`'s logs: a `FAILED` status usually means the
file is not a real H.264 `.mp4`.

**`https://` does not work for the website.**
The S3 website endpoint is HTTP only. Use `http://`, or put CloudFront in front of it.

**`ImportError: failed to find libmagic. Check your installation`.**
python-magic is only a wrapper, the actual detection is done by the `libmagic` C library, which
Poetry can't install. Install it with `brew install libmagic` (macOS) or
`sudo apt install libmagic1` (Debian / Ubuntu).

**`Access denied. The bucket may belong to another AWS account. (403)` for a bucket you never created.**
Bucket names are global, so common names like `my-bucket` are already taken by someone else. Pick a
unique name, e.g. with your name and a date.

**`ModuleNotFoundError: No module named 's3_manager'` on macOS with Python 3.13+.**
Python skips `.pth` files that have the macOS "hidden" file flag, and on some setups files inside an
in-project `.venv` folder get this flag. I fixed it by using Poetry's default virtualenv location
(outside the project folder) instead of `virtualenvs.in-project = true`.
