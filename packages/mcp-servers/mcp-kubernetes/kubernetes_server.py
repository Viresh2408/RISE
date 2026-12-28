"""MCP Kubernetes Server (`mcp-kubernetes`).

Exposes Kubernetes cluster read & write tools as an isolated server interface per mcp.md §2.
Supports real Kubernetes API via `kubernetes` Python client with staging namespace support,
and graceful fallback to a mock/staging state fixture for local integration testing.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_LOCAL_ENVIRONMENTS = frozenset({"local", "development", "dev", "test", "ci"})


def _fixture_allowed() -> bool:
    """Fixture (in-memory) cluster state is only valid for local/test runs.

    Staging/production must never report a write as successful when no real
    Kubernetes API is reachable — that would fabricate remediation evidence.
    """
    return os.getenv("ENVIRONMENT", "local").strip().lower() in _LOCAL_ENVIRONMENTS

# Staging pod state store for local/fixture staging test execution
_STAGING_K8S_PODS: Dict[str, Dict[str, Any]] = {
    "staging:auth-service-7890": {
        "namespace": "staging",
        "pod_name": "auth-service-7890",
        "status": "Running",
        "restarts": 3,
        "created_at": time.time() - 3600,
        "restarted_at": None,
    },
    "staging:payment-service-1234": {
        "namespace": "staging",
        "pod_name": "payment-service-1234",
        "status": "Running",
        "restarts": 0,
        "created_at": time.time() - 7200,
        "restarted_at": None,
    },
}


class MCPKubernetesServer:
    """Isolated MCP Kubernetes Server."""

    def __init__(self, kubeconfig_path: Optional[str] = None, in_cluster: bool = False):
        self.kubeconfig_path = kubeconfig_path
        self.in_cluster = in_cluster
        self._k8s_client_available = False
        self._init_k8s_client()

    def _init_k8s_client(self) -> None:
        try:
            from kubernetes import config
            if self.in_cluster:
                config.load_incluster_config()
                self._k8s_client_available = True
            elif self.kubeconfig_path:
                config.load_kube_config(config_file=self.kubeconfig_path)
                self._k8s_client_available = True
            else:
                try:
                    config.load_kube_config()
                    self._k8s_client_available = True
                except Exception:
                    self._k8s_client_available = False
        except ImportError:
            self._k8s_client_available = False

    def handle_tool_call(self, tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch tool call to appropriate handler."""
        handlers = {
            "get_pod_status": self.get_pod_status,
            "get_pod_logs": self.get_pod_logs,
            "restart_pod": self.restart_pod,
            "rollback_deployment": self.rollback_deployment,
            "scale_deployment": self.scale_deployment,
            "get_events": self.get_events,
        }

        if tool_name not in handlers:
            raise ValueError(f"Unknown tool '{tool_name}' on mcp-kubernetes server")

        clean_params = dict(params)
        if "resource_id" in clean_params:
            res_val = clean_params.pop("resource_id")
            if tool_name in ("restart_pod", "get_pod_status", "get_pod_logs"):
                clean_params.setdefault("pod_name", res_val)
            elif tool_name in ("rollback_deployment", "scale_deployment"):
                clean_params.setdefault("deployment_name", res_val)

        if "service_id" in clean_params:
            res_val = clean_params.pop("service_id")
            if tool_name in ("restart_pod", "get_pod_status", "get_pod_logs"):
                clean_params.setdefault("pod_name", res_val)
            elif tool_name in ("rollback_deployment", "scale_deployment"):
                clean_params.setdefault("deployment_name", res_val)

        return handlers[tool_name](**clean_params)

    def get_pod_status(self, namespace: str = "default", pod_name: str = "") -> Dict[str, Any]:
        if self._k8s_client_available:
            try:
                from kubernetes import client
                v1 = client.CoreV1Api()
                pod = v1.read_namespaced_pod(name=pod_name, namespace=namespace)
                return {
                    "namespace": namespace,
                    "pod_name": pod_name,
                    "status": pod.status.phase,
                    "pod_ip": pod.status.pod_ip,
                    "restarts": sum(
                        cs.restart_count for cs in (pod.status.container_statuses or [])
                    ),
                }
            except Exception as exc:
                logger.warning("K8s API get_pod_status failed: %s", exc)
                if not _fixture_allowed():
                    return {
                        "namespace": namespace,
                        "pod_name": pod_name,
                        "status": "unavailable",
                        "error": f"kubernetes_api_error: {exc}",
                    }

        if not _fixture_allowed():
            return {
                "namespace": namespace,
                "pod_name": pod_name,
                "status": "unavailable",
                "error": "kubernetes_api_unavailable",
            }

        key = f"{namespace}:{pod_name}"
        pod_info = _STAGING_K8S_PODS.get(key, {
            "namespace": namespace,
            "pod_name": pod_name,
            "status": "Running",
            "restarts": 0,
        })
        return pod_info

    def get_pod_logs(self, namespace: str = "default", pod_name: str = "", tail_lines: int = 100) -> Dict[str, Any]:
        if self._k8s_client_available:
            try:
                from kubernetes import client
                v1 = client.CoreV1Api()
                logs = v1.read_namespaced_pod_log(name=pod_name, namespace=namespace, tail_lines=tail_lines)
                return {"namespace": namespace, "pod_name": pod_name, "logs": logs}
            except Exception as exc:
                logger.warning("K8s API get_pod_logs failed: %s", exc)
                if not _fixture_allowed():
                    return {
                        "namespace": namespace,
                        "pod_name": pod_name,
                        "logs": None,
                        "status": "unavailable",
                        "error": f"kubernetes_api_error: {exc}",
                    }

        if not _fixture_allowed():
            return {
                "namespace": namespace,
                "pod_name": pod_name,
                "logs": None,
                "status": "unavailable",
                "error": "kubernetes_api_unavailable",
            }

        return {
            "namespace": namespace,
            "pod_name": pod_name,
            "logs": f"[STAGING LOG] Service {pod_name} tail={tail_lines} lines\n[INFO] Application ready\n[ERROR] Connection reset",
        }

    def restart_pod(self, namespace: str = "staging", pod_name: str = "", **kwargs: Any) -> Dict[str, Any]:
        """Restart target pod in Kubernetes (deletes pod so controller recreates it)."""
        pod_name = pod_name or kwargs.get("pod") or kwargs.get("pod_id") or "default-pod"
        namespace = namespace or kwargs.get("namespace", "staging")
        restarted_real = False
        if self._k8s_client_available:
            try:
                from kubernetes import client
                v1 = client.CoreV1Api()
                v1.delete_namespaced_pod(name=pod_name, namespace=namespace)
                restarted_real = True
            except Exception as exc:
                logger.warning("K8s API delete_namespaced_pod failed (%s), falling back to staging store", exc)

        if not restarted_real and not _fixture_allowed():
            return {
                "status": "failed",
                "success": False,
                "message": f"Pod '{pod_name}' in namespace '{namespace}' was not restarted",
                "error": "kubernetes_api_unavailable",
                "namespace": namespace,
                "real_k8s_api_used": False,
            }

        key = f"{namespace}:{pod_name}"
        if key not in _STAGING_K8S_PODS:
            _STAGING_K8S_PODS[key] = {
                "namespace": namespace,
                "pod_name": pod_name,
                "status": "Running",
                "restarts": 0,
                "created_at": time.time(),
            }

        _STAGING_K8S_PODS[key]["status"] = "Terminating/Restarting"
        _STAGING_K8S_PODS[key]["restarted_at"] = time.time()
        _STAGING_K8S_PODS[key]["restarts"] += 1
        _STAGING_K8S_PODS[key]["status"] = "Running"

        return {
            "status": "success",
            "message": f"Pod '{pod_name}' in namespace '{namespace}' successfully restarted",
            "restarted_pod": pod_name,
            "namespace": namespace,
            "restarts_total": _STAGING_K8S_PODS[key]["restarts"],
            "real_k8s_api_used": restarted_real,
        }

    def rollback_deployment(self, namespace: str = "staging", deployment_name: str = "", **kwargs: Any) -> Dict[str, Any]:
        deployment_name = deployment_name or kwargs.get("deploy") or kwargs.get("deployment") or "default-deploy"
        namespace = namespace or kwargs.get("namespace", "staging")

        if self._k8s_client_available:
            try:
                from kubernetes import client
                apps = client.AppsV1Api()
                dep = apps.read_namespaced_deployment(name=deployment_name, namespace=namespace)
                match = getattr(dep.spec.selector, "match_labels", None) or {}
                label_selector = ",".join(f"{k}={v}" for k, v in match.items())
                rs_list = apps.list_namespaced_replica_set(
                    namespace=namespace, label_selector=label_selector or None
                )
                revisions: List[tuple[int, Any]] = []
                for rs in rs_list.items:
                    annotations = getattr(rs.metadata, "annotations", None) or {}
                    try:
                        revisions.append(
                            (int(annotations.get("deployment.kubernetes.io/revision", "")), rs)
                        )
                    except (TypeError, ValueError):
                        continue
                revisions.sort(key=lambda item: item[0])
                if len(revisions) < 2:
                    return {
                        "status": "failed",
                        "success": False,
                        "error": "no_previous_revision",
                        "namespace": namespace,
                        "deployment": deployment_name,
                        "real_k8s_api_used": True,
                    }
                previous_revision, previous_rs = revisions[-2]
                apps.patch_namespaced_deployment(
                    name=deployment_name,
                    namespace=namespace,
                    body={"spec": {"template": previous_rs.spec.template}},
                )
                return {
                    "status": "success",
                    "success": True,
                    "message": (
                        f"Deployment '{deployment_name}' in namespace '{namespace}' "
                        f"rolled back to revision {previous_revision}"
                    ),
                    "namespace": namespace,
                    "deployment": deployment_name,
                    "previous_revision": previous_revision,
                    "real_k8s_api_used": True,
                }
            except Exception as exc:
                logger.warning("K8s API rollback_deployment failed: %s", exc)
                if not _fixture_allowed():
                    return {
                        "status": "failed",
                        "success": False,
                        "error": f"kubernetes_api_error: {exc}",
                        "namespace": namespace,
                        "deployment": deployment_name,
                        "real_k8s_api_used": False,
                    }

        if not _fixture_allowed():
            return {
                "status": "failed",
                "success": False,
                "error": "kubernetes_api_unavailable",
                "namespace": namespace,
                "deployment": deployment_name,
                "real_k8s_api_used": False,
            }

        return {
            "status": "success",
            "success": True,
            "message": f"Deployment '{deployment_name}' in namespace '{namespace}' rolled back to previous revision (staging fixture)",
            "namespace": namespace,
            "deployment": deployment_name,
            "real_k8s_api_used": False,
            "simulated": True,
        }

    def scale_deployment(self, namespace: str = "staging", deployment_name: str = "", replicas: int = 1, **kwargs: Any) -> Dict[str, Any]:
        deployment_name = deployment_name or kwargs.get("deploy") or kwargs.get("deployment") or "default-deploy"
        namespace = namespace or kwargs.get("namespace", "staging")

        if self._k8s_client_available:
            try:
                from kubernetes import client
                apps = client.AppsV1Api()
                apps.patch_namespaced_deployment_scale(
                    name=deployment_name,
                    namespace=namespace,
                    body={"spec": {"replicas": replicas}},
                )
                return {
                    "status": "success",
                    "success": True,
                    "message": f"Scaled deployment '{deployment_name}' in namespace '{namespace}' to {replicas} replicas",
                    "namespace": namespace,
                    "deployment": deployment_name,
                    "replicas": replicas,
                    "real_k8s_api_used": True,
                }
            except Exception as exc:
                logger.warning("K8s API scale_deployment failed: %s", exc)
                if not _fixture_allowed():
                    return {
                        "status": "failed",
                        "success": False,
                        "error": f"kubernetes_api_error: {exc}",
                        "namespace": namespace,
                        "deployment": deployment_name,
                        "real_k8s_api_used": False,
                    }

        if not _fixture_allowed():
            return {
                "status": "failed",
                "success": False,
                "error": "kubernetes_api_unavailable",
                "namespace": namespace,
                "deployment": deployment_name,
                "real_k8s_api_used": False,
            }

        return {
            "status": "success",
            "success": True,
            "message": f"Scaled deployment '{deployment_name}' in namespace '{namespace}' to {replicas} replicas (staging fixture)",
            "namespace": namespace,
            "deployment": deployment_name,
            "replicas": replicas,
            "real_k8s_api_used": False,
            "simulated": True,
        }

    def get_events(self, namespace: str = "staging") -> Dict[str, Any]:
        if self._k8s_client_available:
            try:
                from kubernetes import client
                v1 = client.CoreV1Api()
                ev_list = v1.list_namespaced_event(namespace=namespace)
                events = [
                    {
                        "type": ev.type,
                        "reason": ev.reason,
                        "message": ev.message,
                        "involved_object": getattr(ev.involved_object, "name", None),
                    }
                    for ev in ev_list.items
                ]
                return {
                    "namespace": namespace,
                    "events": events,
                    "real_k8s_api_used": True,
                }
            except Exception as exc:
                logger.warning("K8s API get_events failed: %s", exc)
                if not _fixture_allowed():
                    return {
                        "namespace": namespace,
                        "events": [],
                        "status": "unavailable",
                        "error": f"kubernetes_api_error: {exc}",
                        "real_k8s_api_used": False,
                    }

        if not _fixture_allowed():
            return {
                "namespace": namespace,
                "events": [],
                "status": "unavailable",
                "error": "kubernetes_api_unavailable",
                "real_k8s_api_used": False,
            }

        return {
            "namespace": namespace,
            "events": [
                {"type": "Warning", "reason": "Unhealthy", "message": "Readiness probe failed"},
                {"type": "Normal", "reason": "Killing", "message": "Stopping container auth"},
            ],
            "real_k8s_api_used": False,
            "simulated": True,
        }

    def get_resource_topology(self, cluster: str = "default") -> Dict[str, Any]:
        return {
            "cluster": cluster,
            "services": ["auth-service", "payment-service"],
            "namespaces": ["default", "staging", "prod"],
        }
