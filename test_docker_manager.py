from app.runtime.docker_manager import DockerManager


manager = DockerManager()

container = manager.client.containers.create(
    image=manager.worker_image,
    environment={
        "TASK_ID": "RUNTIME-001",
        "TASK_TITLE": "Runtime Container Test",
        "TASK_DESCRIPTION": "Test dynamic container creation from NextGen Collab.",
        "GH_TOKEN": "TEST_TOKEN",
        "COPILOT_GITHUB_TOKEN": "TEST_COPILOT_TOKEN",
    },
)

print("Container created successfully")
print(f"Container ID: {container.id}")
print(f"Container name: {container.name}")

container.remove(force=True)

print("Container removed successfully")