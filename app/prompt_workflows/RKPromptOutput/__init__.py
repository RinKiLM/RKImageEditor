"""Optional ComfyUI text output node used by the Florence template."""
class RKPromptOutput:
    @classmethod
    def INPUT_TYPES(cls):return {'required':{'text':('STRING',{'forceInput':True})}}
    RETURN_TYPES=('STRING',)
    FUNCTION='output'
    OUTPUT_NODE=True
    CATEGORY='RK/Prompt'
    def output(self,text):return {'ui':{'text':[str(text)]},'result':(str(text),)}

NODE_CLASS_MAPPINGS={'RKPromptOutput':RKPromptOutput}
