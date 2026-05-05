 ## Setup lần đầu

1. Clone repo về máy
2. Tạo Service Account trên Google Cloud Console
   - Vào IAM & Admin → Service Accounts → Create Service Account
   - Cấp quyền: BigQuery Editor, Storage Object Viewer
   - Tạo key JSON → download về máy
   - Đặt file JSON ra ngoài thư mục project, ví dụ: C:\credentials\pipeline-sa.json

3. Copy file .env
   cp .env.example .env

4. Điền thông tin vào .env
   GOOGLE_APPLICATION_CREDENTIALS=C:\credentials\pipeline-sa.json # đường dẫn tuyệt đối đến file JSON vừa tải về
   GCP_PROJECT_ID=project-id
   DRIVE_ROOT_FOLDER_ID=drive-folder-id
