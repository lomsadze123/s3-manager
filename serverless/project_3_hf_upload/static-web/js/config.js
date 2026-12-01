// Only used when index.html is opened straight from disk. When the page comes from the Lambda
// (GET /), show_form replaces this file with the real API URL and the model list from handler.py.
window.UPLOAD_API_URL = "";
window.MODELS = {
  "facebook/detr-resnet-50": "Object detection (DETR ResNet-50)",
  "api-ninjas/objectdetection": "Object detection (API Ninjas, no Hugging Face credits needed)",
};
window.MAX_IMAGE_BYTES = 4 * 1024 * 1024;
