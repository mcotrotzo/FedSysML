import json
import os
import boto3


def _payload_value(strategy_result):
    if isinstance(strategy_result, dict) and "strategyResult" in strategy_result:
        strategy_result = strategy_result["strategyResult"]

    if isinstance(strategy_result, dict) and "body" in strategy_result:
        strategy_result = strategy_result["body"]

    if isinstance(strategy_result, str):
        try:
            return json.loads(strategy_result)
        except json.JSONDecodeError:
            return strategy_result

    return strategy_result


def _publish(topic, payload):
    feedback_type = os.environ.get('FEEDBACK_TYPE', 'INTERNAL').upper()

    if feedback_type == "INTERNAL":
        iot_client = boto3.client('iot-data')
        iot_client.publish(topic=topic, qos=1, payload=payload)

    elif feedback_type == "EXTERNAL":
        import paho.mqtt.client as mqtt

        broker_url = os.environ.get('BROKER_URL')
        broker_port = int(os.environ.get('BROKER_PORT', 1883))
        username = os.environ.get('BROKER_USERNAME')
        password = os.environ.get('BROKER_PASSWORD')

        if not broker_url:
            raise ValueError("BROKER_URL is required for external feedback")

        client = mqtt.Client()
        if username and password:
            client.username_pw_set(username, password)
        if os.environ.get('USE_TLS', 'false').lower() == 'true':
            client.tls_set()

        connected = False
        loop_started = False
        try:
            client.connect(broker_url, broker_port, 60)
            connected = True
            client.loop_start()
            loop_started = True
            result = client.publish(topic, payload, qos=1)
            result.wait_for_publish(timeout=30)
        finally:
            if loop_started:
                client.loop_stop()
            if connected:
                client.disconnect()

    else:
        raise ValueError(f"Unsupported feedback type: {feedback_type}")


def _federation_topics():
    # topics of feedback.topics from federation.json, shipped next to the pipeline
    for root in (os.environ.get("LAMBDA_TASK_ROOT"), os.path.dirname(os.path.dirname(__file__))):
        if root and os.path.isfile(os.path.join(root, "federation.json")):
            with open(os.path.join(root, "federation.json"), encoding="utf-8") as f:
                return set(json.load(f).get("topics", {}).values())
    return set()


def publish_feedback(strategy_result):
    """Publish the result of a strategy.

    A result with "messages" ([{"topic": ..., "body": ...}]) publishes every message to its
    topic; each topic must be one of the topics of the federation (feedback.topic or
    feedback.topics). Any other result is published to feedback.topic as before.
    """
    feedback_type = os.environ.get('FEEDBACK_TYPE', 'INTERNAL').upper()
    if feedback_type not in ("INTERNAL", "EXTERNAL"):
        raise ValueError(f"Unsupported feedback type: {feedback_type}")

    default_topic = os.environ.get('FEEDBACK_TOPIC')

    if isinstance(strategy_result, dict) and "messages" in strategy_result:
        allowed = _federation_topics() | ({default_topic} if default_topic else set())
        for message in strategy_result["messages"]:
            topic = message["topic"]
            if topic not in allowed:
                raise ValueError(f"Topic '{topic}' is not a feedback topic of this federation: {sorted(allowed)}")
            _publish(topic, json.dumps(_payload_value(message)))
    else:
        if not default_topic and _federation_topics():
            raise ValueError("This federation has no feedback.topic, return 'messages' with a topic each")
        _publish(default_topic or 'default/topic', json.dumps(_payload_value(strategy_result)))

    return {
        'statusCode': 200,
        'body': json.dumps('Feedback sent successfully')
    }


def lambda_handler(event, context):
    return publish_feedback(event)
