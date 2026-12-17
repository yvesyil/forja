terraform {
  required_version = ">= 1.8.0, < 2.0.0"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "= 2.27.0"
    }
  }
}

# API credentials come from OVH_APPLICATION_KEY, OVH_APPLICATION_SECRET
# and OVH_CONSUMER_KEY in the operator's environment.
provider "ovh" {
  endpoint = "ovh-eu"
}

variable "project_id" {
  description = "Existing OVHcloud Public Cloud project ID."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.project_id))
    error_message = "Use the 32-character hexadecimal Public Cloud project ID."
  }
}

variable "region" {
  description = "Uppercase OVH API region, such as SBG."
  type        = string
  default     = "SBG"
  validation {
    condition     = can(regex("^[A-Z][A-Z0-9-]+$", var.region))
    error_message = "Use the uppercase region from the cloud project."
  }
}

variable "bucket_name" {
  description = "Unique private bucket name for Forgejo LFS."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.bucket_name))
    error_message = "Use 3 to 63 lowercase letters, digits or hyphens, with no hyphen at either end."
  }
}

resource "ovh_cloud_storage_object_bucket" "lfs" {
  service_name = var.project_id
  region       = var.region
  name         = var.bucket_name

  versioning = { status = "ENABLED" }
  encryption = { algorithm = "AES256" }

  lifecycle {
    prevent_destroy = true
  }
}

output "bucket_name" {
  value = ovh_cloud_storage_object_bucket.lfs.name
}
