variable "yc_token" {
  type        = string
  sensitive   = true
  description = "IAM token or OAuth token for Yandex Cloud"
}

variable "yc_cloud_id" {
  type = string
  sensitive   = true
}

variable "yc_folder_id" {
  type = string
  sensitive   = true
}

variable "yc_zone" {
  type    = string
  default = "ru-central1-a"
}

variable "ssh_public_key" {
  type = string
  sensitive   = true
}

variable "personal_ip" {
  type = string
  sensitive = true
}

# --- Переменные для виртуальной машины --
variable "vm_name" {
  type = string
  default = "recsys-vm"
}

variable "vm_cores" {
  type = number
  default = 2 
}

variable "vm_image" {
  type = string
  default = "fd8r0v09kl2c3005r22s"
}

variable "vm_ram" {
  type = number
  default = 4
}

variable "vm_hdd" {
  type = number
  default = 20
}

variable "vm_ssd" {
  type = number
  default = 15
}

variable "vm_net" {
  type = string
  default = "recsys-net"
}

variable "vm_subnet" {
  type = string
  default = "recsys-subnet"
}

